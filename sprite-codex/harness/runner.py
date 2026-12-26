# -*- coding: utf-8 -*-
"""Automated render pipeline: parse -> (optional Qwen rewrite) -> stop
llama-server -> SDXL baker -> ALWAYS restart llama-server -> visual QA.

Safety: this module is the only place allowed to stop/start llama-server,
and it mirrors D:\\LLM\\art-gen\\run-art-batch.ps1 (-SwapLlama pattern):
the restart happens in a finally block, even on bake failure or cancel.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import clip_trim
import manifest_builder
import parser as desc_parser
import prompts
import qa

HARNESS_DIR = Path(__file__).resolve().parent
RUNS_DIR = HARNESS_DIR / "runs"
UPLOADS_DIR = HARNESS_DIR / "uploads"

VENV_PYTHON = r"D:\LLM\art-gen\.venv\Scripts\python.exe"
BAKER = r"D:\LLM\art-gen\bake_art.py"
START_QWEN = r"D:\LLM\start-qwen4.ps1"
U2NET_HOME = r"D:\LLM\art-gen\u2net-cache"
HF_HOME = r"D:\LLM\art-gen\hf-cache"
LLAMA_HEALTH_URL = "http://127.0.0.1:8080/health"

# LLM endpoints the harness can use for prompt rewriting + visual QA.
LLM_TARGETS = {
    "local": "http://127.0.0.1:8080",       # Alienware llama-server (default)
    "monolith": "http://192.168.53.51:8080",  # Monolith llama-qwen4 container
}
LLM_LABELS = {"local": "Local (Alienware)", "monolith": "Monolith (Remote)"}
DEFAULT_LLM_TARGET = "local"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0

_TERMINAL_STAGES = ("done", "idle", "failed", "cancelled")

STAGES = ["idle", "preparing_prompts", "stopping_qwen", "rendering",
          "starting_qwen", "visual_qa", "done"]

PROGRESS_RE = re.compile(r"\[(\d+)/(\d+)\]\s+([A-Za-z]+)/(\S+)_v(\d+)\s+seed=(\S+)")


# ---------------------------------------------------------------- llama-server control
def llama_pids() -> list:
    """PIDs of running llama-server.exe (same technique as bake_art.py)."""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20,
            creationflags=CREATE_NO_WINDOW,
        ).stdout
    except Exception:  # noqa: BLE001
        return []
    pids = []
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 2 and row[0].lower() == "llama-server.exe":
            try:
                pids.append(int(row[1]))
            except ValueError:
                pass
    return pids


def stop_llama(timeout: float = 45.0) -> list:
    """Stop llama-server cleanly (same pattern as run-art-batch.ps1).
    Returns the PIDs that were stopped."""
    pids = llama_pids()
    if not pids:
        return []
    for pid in pids:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, creationflags=CREATE_NO_WINDOW)
    deadline = time.time() + timeout
    while llama_pids() and time.time() < deadline:
        time.sleep(0.5)
    time.sleep(2.0)  # let the driver release VRAM
    return pids


def start_llama() -> None:
    """Restart Qwen via D:\\LLM\\start-qwen4.ps1 (never modified)."""
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", START_QWEN],
        creationflags=CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def wait_llama_health(timeout: float = 600.0) -> bool:
    """Wait until GET /health returns {"status": "ok"}."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            h = prompts.http_json_get(LLAMA_HEALTH_URL, timeout=5.0)
            if h and h.get("status") == "ok":
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(3.0)
    return False


# ---------------------------------------------------------------- LLM target selection
def normalize_llm_url(url) -> str:
    """Validate a user-supplied llama-server base URL (http/https only)."""
    s = str(url or "").strip().rstrip("/")
    if not s or any(ch.isspace() for ch in s):
        raise ValueError("llm url is empty or contains whitespace")
    p = urlparse(s)
    if p.scheme not in ("http", "https"):
        raise ValueError("llm url must start with http:// or https://")
    if not p.hostname:
        raise ValueError("llm url is missing a host")
    if p.username or p.password:
        raise ValueError("llm url must not contain credentials")
    return s


def resolve_llm(llm_target=None, llm_url=None) -> tuple:
    """Resolve (llm_target, llm_url). Defaults to local Alienware.

    llm_target: "local" | "monolith" (case-insensitive; None -> "local").
    llm_url: optional explicit http(s) base URL; when it matches a preset the
    preset name is used, otherwise the target becomes "custom".
    Raises ValueError on an unknown target or invalid URL.
    """
    target = str(llm_target).strip().lower() if llm_target not in (None, "") else ""
    if llm_url not in (None, ""):
        url = normalize_llm_url(llm_url)
        for name, preset in LLM_TARGETS.items():
            if url.lower() == preset.lower():
                return name, preset
        if target and target not in LLM_TARGETS and target != "custom":
            raise ValueError(f"unknown llm target '{target}'")
        return "custom", url
    if not target:
        target = DEFAULT_LLM_TARGET
    if target not in LLM_TARGETS:
        raise ValueError(f"unknown llm target '{target}' (use local or monolith)")
    return target, LLM_TARGETS[target]


def is_remote_llm(llm_target, llm_url) -> bool:
    """True when QA/prompt LLM lives off this machine (e.g. Monolith), so
    Alienware's llama-server must NOT be (re)started by the harness."""
    if llm_target == "monolith":
        return True
    try:
        host = (urlparse(str(llm_url or "")).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    return host not in _LOCAL_HOSTS


def _fetch_json_status(url: str, timeout: float = 3.0):
    """GET url; returns (http_code, parsed_json_or_None). Raises on
    connection failure. HTTP error codes (e.g. 503 while loading) are
    returned rather than raised."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code = getattr(r, "status", 200)
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        code = exc.code
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            raw = ""
    data = None
    if raw.strip():
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
    return code, data


def check_llm_health(llm_target=None, llm_url=None, timeout: float = 3.0) -> dict:
    """Quick health probe of a llama-server endpoint.

    Returns {ok, target, url, status: ok|loading|offline, vision,
    model_alias, message}. Raises ValueError for a bad target/url.
    """
    target, url = resolve_llm(llm_target, llm_url)
    label = LLM_LABELS.get(target, url)
    if target == "local":
        offline_msg = "Offline - start llama-server on Alienware"
    elif target == "monolith":
        offline_msg = "Offline - start llama-qwen4 on Monolith"
    else:
        offline_msg = "Offline - needs to be started"
    offline_msg = offline_msg.replace(" - ", " \u2014 ")
    result = {"ok": False, "target": target, "url": url, "status": "offline",
              "vision": None, "model_alias": None, "message": offline_msg}
    try:
        code, health = _fetch_json_status(url + "/health", timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - refused / timeout / DNS
        result["message"] = f"{offline_msg} ({type(exc).__name__})"
        return result
    hstatus = ""
    if isinstance(health, dict):
        hstatus = str(health.get("status") or "").lower()
        err = health.get("error")
        if isinstance(err, dict):
            hstatus += " " + str(err.get("message") or "").lower()
    if code == 200 and (hstatus == "ok" or not hstatus):
        result.update(ok=True, status="ok")
    elif code == 503 or "load" in hstatus:
        result.update(status="loading",
                      message=f"Loading - {label} is starting up")
        result["message"] = result["message"].replace(" - ", " \u2014 ")
        return result
    else:
        result["message"] = f"{offline_msg} (HTTP {code})"
        return result

    try:
        pcode, props = _fetch_json_status(url + "/props", timeout=timeout)
        if pcode == 200 and isinstance(props, dict):
            alias = props.get("model_alias")
            result["model_alias"] = str(alias) if alias else None
            mods = props.get("modalities")
            if isinstance(mods, dict) and "vision" in mods:
                result["vision"] = bool(mods.get("vision"))
    except Exception:  # noqa: BLE001 - props is informational only
        pass
    bits = []
    if result["model_alias"]:
        bits.append(result["model_alias"])
    if result["vision"] is True:
        bits.append("vision")
    elif result["vision"] is False:
        bits.append("no vision")
    result["message"] = "Up" + (" \u00b7 " + " \u00b7 ".join(bits) if bits else "")
    return result


# Serializes JSON writes so threads in this process never race each other on
# the same state file (Windows raises [WinError 5] Access is denied on replace).
_WRITE_LOCK = threading.Lock()
_REPLACE_ATTEMPTS = 10
_DIRECT_WRITE_ATTEMPTS = 3


def _replace_backoff(attempt: int) -> float:
    return min(0.02 * (attempt + 1), 0.15)


def write_json_atomic(path: Path, obj) -> None:
    """Write JSON to `path` via a unique temp file + os.replace.

    On Windows, os.replace() raises PermissionError ([WinError 5]) when another
    thread/process or an antivirus/indexer briefly holds a handle on the target
    or the temp file. We retry with a short backoff, and if the replace keeps
    being denied, fall back to writing the target directly. The temp file is
    always cleaned up.
    """
    path = Path(path)
    data = json.dumps(obj, indent=2, ensure_ascii=False)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _WRITE_LOCK:
        try:
            tmp.write_text(data, encoding="utf-8")
            last_exc: OSError | None = None
            for attempt in range(_REPLACE_ATTEMPTS):
                try:
                    os.replace(tmp, path)
                    return
                except OSError as exc:  # includes PermissionError (WinError 5/32)
                    last_exc = exc
                    if attempt < _REPLACE_ATTEMPTS - 1:
                        time.sleep(_replace_backoff(attempt))
            if not isinstance(last_exc, PermissionError):
                raise last_exc  # type: ignore[misc]
            # Replace kept being denied: write straight to the target.
            for attempt in range(_DIRECT_WRITE_ATTEMPTS):
                try:
                    path.write_text(data, encoding="utf-8")
                    return
                except OSError:
                    if attempt == _DIRECT_WRITE_ATTEMPTS - 1:
                        raise
                    time.sleep(_replace_backoff(attempt))
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
# ---------------------------------------------------------------- run manager
class RunManager:
    """Owns at most one active run. Thread-safe state persisted to
    runs/<run_id>/state.json and results.json after every update."""

    def __init__(self, runs_dir: Path = RUNS_DIR):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.thread = None
        self.proc = None            # baker child process
        self.cancel_requested = False
        self.stopped_llama = False  # did WE stop llama-server?
        self._scores = []           # overall scores of QA-rated sprites this run
        self.state = {"run_id": None, "stage": "idle", "log": []}
        self._log = deque(maxlen=400)

    # -- state helpers -----------------------------------------------------
    def _now(self):
        return datetime.now().strftime("%H:%M:%S")

    def log(self, msg: str) -> None:
        line = f"[{self._now()}] {msg}"
        self._log.append(line)
        print(line, flush=True)
        if self.state.get("run_id"):
            self._persist_state()

    def _persist_state(self) -> None:
        rid = self.state.get("run_id")
        if not rid:
            return
        run_dir = self.runs_dir / rid
        run_dir.mkdir(parents=True, exist_ok=True)
        snap = dict(self.state)
        snap["log"] = list(self._log)[-200:]
        try:
            write_json_atomic(run_dir / "state.json", snap)
        except OSError as exc:
            # A transient file lock must never kill the pipeline thread; the
            # in-memory state is still served by /api/status and the next
            # persist will write the latest snapshot.
            print(f"[warn] could not persist state.json for {rid}: {exc}",
                  file=sys.stderr, flush=True)

    def set_stage(self, stage: str, **extra) -> None:
        prev = self.state.get("stage")
        self.state["stage"] = stage
        if stage != prev or not self.state.get("stage_started_at"):
            # new stage: restart the stage clock and clear stage throughput
            self.state["stage_started_at"] = time.time()
            self.state["items_per_min"] = None
            self.state["eta_seconds"] = None
        self.state.update(extra)
        if stage in _TERMINAL_STAGES:
            self.state["current_item"] = None
            if self.state.get("run_id") and not self.state.get("finished_at"):
                self.state["finished_at"] = time.time()
        self.log(f"stage -> {stage}")
        self._persist_state()

    def snapshot(self) -> dict:
        with self.lock:
            snap = dict(self.state)
            snap["log"] = list(self._log)
            snap["llama_running"] = bool(llama_pids())
        return snap

    def results(self) -> list:
        rid = self.state.get("run_id")
        if not rid:
            return []
        p = self.runs_dir / rid / "results.json"
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return []
        return []

    # -- live progress / sprite telemetry ------------------------------------
    def _pip_id(self, iid: str, k: int) -> str:
        """Pip id: the sprite id, or <id>_v<k> when the run has variants."""
        if int(self.state.get("variants") or 1) > 1:
            return f"{iid}_v{k}"
        return str(iid)

    def _pips(self) -> list:
        pips = self.state.get("sprite_pips")
        if not isinstance(pips, list):
            pips = []
            self.state["sprite_pips"] = pips
        return pips

    def _find_pip(self, pid: str):
        for p in self._pips():
            if p.get("id") == pid:
                return p
        return None

    def _init_pips(self, entries: list) -> None:
        variants = int(self.state.get("variants") or 1)
        self.state["sprite_pips"] = [
            {"id": self._pip_id(e["id"], k), "status": "queued", "score": None}
            for e in entries for k in range(variants)
        ]

    def _set_entry_pips(self, iid: str, status: str, only_if=None) -> None:
        variants = int(self.state.get("variants") or 1)
        for k in range(variants):
            p = self._find_pip(self._pip_id(iid, k))
            if p is not None and (only_if is None or p.get("status") in only_if):
                p["status"] = status

    def _clear_active_pips(self, fallback: str = "queued") -> None:
        for p in self._pips():
            if p.get("status") == "active":
                p["status"] = fallback

    def _update_rate(self, done: int, total: int) -> None:
        """items_per_min / eta_seconds for the current stage (>=1 done)."""
        started = self.state.get("stage_started_at")
        if not started or done < 1:
            self.state["items_per_min"] = None
            self.state["eta_seconds"] = None
            return
        elapsed = max(time.time() - float(started), 1e-3)
        self.state["items_per_min"] = round(done / (elapsed / 60.0), 2)
        remaining = int(total or 0) - int(done)
        if remaining > 0:
            self.state["eta_seconds"] = int(round(remaining * elapsed / done))
        else:
            self.state["eta_seconds"] = None

    def _record_score(self, pid: str, scores) -> None:
        """Update pip + live QA summary after one sprite finishes QA."""
        p = self._find_pip(pid)
        overall = None
        if isinstance(scores, dict) and isinstance(scores.get("overall"), (int, float)): 
            overall = float(scores["overall"])
        if p is not None:
            p["status"] = "scored" if overall is not None else "rendered"
            p["score"] = overall
        if overall is None:
            return
        vals = self._scores
        vals.append(overall)
        self.state["scored_count"] = len(vals)
        self.state["avg_score"] = round(sum(vals) / len(vals), 2)
        self.state["best_score"] = round(max(vals), 2)
        self.state["last_sprite"] = {"id": pid, "score": overall}

    # -- public API ----------------------------------------------------------
    def start(self, source: str, variants: int = 2, size=(64, 64),
              rewrite: bool = True, llm_target: str = DEFAULT_LLM_TARGET,
              llm_url: str | None = None) -> str:
        llm_target, llm_url = resolve_llm(llm_target, llm_url)
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError("a run is already in progress")
            self.cancel_requested = False
            self.stopped_llama = False
            rid = datetime.now().strftime("%Y%m%d_%H%M%S")
            run_dir = self.runs_dir / rid
            run_dir.mkdir(parents=True, exist_ok=True)
            self._log.clear()
            self.proc = None
            self.state = {
                "run_id": rid,
                "stage": "preparing_prompts",
                "source": str(source),
                "variants": int(variants),
                "size": [int(size[0]), int(size[1])],
                "rewrite": bool(rewrite),
                "llm_target": llm_target,
                "llm_url": llm_url,
                "created": datetime.now().isoformat(timespec="seconds"),
                "render_done": 0, "render_total": 0,
                "qa_done": 0, "qa_total": 0,
                "error": None,
                # live progress + sprite telemetry (Mini Neural Core)
                "prep_done": 0, "prep_total": 0,
                "current_item": None,
                "started_at": time.time(),
                "stage_started_at": time.time(),
                "finished_at": None,
                "items_per_min": None,
                "eta_seconds": None,
                "avg_score": None, "best_score": None,
                "scored_count": 0,
                "last_sprite": None,
                "sprite_pips": [],
            }
            self._scores = []
            self.log(f"run {rid} started from {source}")
            self.log(f"LLM: {LLM_LABELS.get(llm_target, llm_target)} at {llm_url}"
                     + (" (Alienware llama-server will not be restarted)"
                        if is_remote_llm(llm_target, llm_url) else ""))
            self._persist_state()
            self.thread = threading.Thread(target=self._pipeline,
                                           args=(str(source), run_dir), daemon=True)
            self.thread.start()
            return rid

    def cancel(self) -> bool:
        with self.lock:
            if not (self.thread and self.thread.is_alive()):
                return False
            self.cancel_requested = True
            self.log("cancel requested")
            proc = self.proc
            if proc and proc.poll() is None:
                try:
                    proc.kill()
                    self.log("killed baker child process")
                except Exception as exc:  # noqa: BLE001
                    self.log(f"failed to kill baker: {exc}")
            return True
            return True

    # -- pipeline ------------------------------------------------------------
    def _pipeline(self, source: str, run_dir: Path) -> None:
        try:
            entries = self._prepare(source, run_dir)
            if self.cancel_requested:
                self._finish_cancelled()
                return
            bake_ok = False
            try:
                self._stop_llama_stage()
                bake_ok = self._render_stage(run_dir, entries)
            finally:
                if self._remote_llm():
                    # Remote LLM (Monolith): QA runs there, so never start
                    # Alienware's llama-server. Local one was stopped above
                    # (if it was running) so SDXL gets the full 12 GB VRAM.
                    self._remote_llm_ready_stage()
                else:
                    # ALWAYS restart llama-server, even on failure/cancel, and
                    # wait for /health before QA. If it was not running before,
                    # still start it.
                    self._restart_llama_stage()
            if self.cancel_requested:
                self._finish_cancelled()
                return
            if not bake_ok:
                self.state["stage"] = "failed"
                self._mark_terminal()
                self.state["error"] = "baker failed; see log"
                self.log("run FAILED during rendering")
                self._persist_state()
                return
            self._qa_stage(run_dir, entries)
            if self.cancel_requested:
                self._finish_cancelled()
                return
            self.set_stage("done")
            self.log("run complete")
            self._persist_state()
        except Exception as exc:  # noqa: BLE001
            self.state["stage"] = "failed"
            self._mark_terminal()
            self.state["error"] = str(exc)
            self.log(f"run FAILED: {exc}")
            self.log(traceback.format_exc(limit=4))
            try:
                if (self.stopped_llama and not llama_pids()
                        and not self._remote_llm()):
                    start_llama()
            except Exception:  # noqa: BLE001
                pass
            self._persist_state()

    def _finish_cancelled(self) -> None:
        self.state["stage"] = "cancelled"
        self._mark_terminal()
        self.log("run cancelled (llama-server restored)" if not llama_pids()
                 else "run cancelled")
        self._persist_state()
    def _mark_terminal(self) -> None:
        """failed/cancelled: clear the active sprite and freeze elapsed."""
        self.state["current_item"] = None
        self.state["eta_seconds"] = None
        self._clear_active_pips("queued")
        if not self.state.get("finished_at"):
            self.state["finished_at"] = time.time()

    def _remote_llm(self) -> bool:
        return is_remote_llm(self.state.get("llm_target", DEFAULT_LLM_TARGET),
                             self.state.get("llm_url"))

    def _llm_url(self) -> str:
        return self.state.get("llm_url") or LLM_TARGETS[DEFAULT_LLM_TARGET]

    def _prepare(self, source: str, run_dir: Path) -> list:
        self.set_stage("preparing_prompts")
        raw = desc_parser.parse_file(source)
        if not raw:
            raise ValueError(f"no sprite descriptions found in {source}")
        entries = desc_parser.normalize_all(raw)
        self.log(f"parsed {len(entries)} descriptions from {source}")
        self.state["prep_total"] = len(entries)
        self.state["prep_done"] = 0
        self._init_pips(entries)
        self._persist_state()

        llm_url = self._llm_url()
        llm_name = LLM_LABELS.get(self.state.get("llm_target"), llm_url)
        do_rewrite = bool(self.state.get("rewrite")) and prompts.llama_is_up(base_url=llm_url)
        if do_rewrite:
            self.log(f"rewriting prompts with Qwen on {llm_name} ({llm_url})")
        elif self.state.get("rewrite"):
            self.log(f"Qwen on {llm_name} ({llm_url}) not up; skipping Qwen rewrite")

        for n, e in enumerate(entries, 1):
            if self.cancel_requested:
                break
            self.state["current_item"] = e["id"]
            self._set_entry_pips(e["id"], "active", only_if=("queued",))
            self._persist_state()
            if do_rewrite:
                rewritten = prompts.rewrite_prompt(e["sdxl_prompt"], base_url=llm_url)
                if rewritten:
                    rewritten = clip_trim.strip_style_boilerplate(rewritten)
                if rewritten:
                    e["sdxl_prompt"] = rewritten
                    self.log(f"  {e['id']}: rewritten")
                else:
                    self.log(f"  {e['id']}: rewrite failed, keeping source text")
            e["sdxl_prompt"] = clip_trim.trim_prompt(e["sdxl_prompt"])
            self._set_entry_pips(e["id"], "queued", only_if=("active",))
            self.state["prep_done"] = n
            self._update_rate(n, len(entries))
            self._persist_state()
        self.state["current_item"] = None
        write_json_atomic(run_dir / "entries.json", entries)

        manifest = manifest_builder.build_manifest(
            entries,
            size=tuple(self.state["size"]),
            variants=self.state["variants"],
        )
        manifest_path = run_dir / "manifest.json"
        manifest_builder.write_manifest(manifest, manifest_path)
        self.state["manifest"] = str(manifest_path)
        self.state["render_total"] = len(entries) * self.state["variants"]
        self.state["qa_total"] = self.state["render_total"]
        self._persist_state()
        self.log(f"manifest ready: {len(manifest['items'])} items x "
                 f"{self.state['variants']} variants")
        return entries

    def _stop_llama_stage(self) -> None:
        self.set_stage("stopping_qwen")
        stopped = stop_llama()
        if stopped:
            self.stopped_llama = True
            self.log(f"stopped llama-server PID {stopped} to free the GPU")
        else:
            self.log("llama-server not running; nothing to stop")
    def _render_stage(self, run_dir: Path, entries: list) -> bool:
        self.set_stage("rendering")
        order = [p["id"] for p in self._pips()]
        nxt = next((p for p in self._pips() if p.get("status") == "queued"), None)
        if nxt is not None:
            nxt["status"] = "active"
            self.state["current_item"] = nxt["id"]
        out_dir = run_dir / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.update({"U2NET_HOME": U2NET_HOME, "HF_HOME": HF_HOME,
                    "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
                    "PYTHONIOENCODING": "utf-8"})
        cmd = [VENV_PYTHON, BAKER,
               "--manifest", str(run_dir / "manifest.json"),
               "--out", str(out_dir),
               "--variants", str(self.state["variants"]),
               "--lora-scale", "1.2"]
        self.log("baker: " + " ".join(cmd))
        self.proc = subprocess.Popen(
            cmd, cwd=str(Path(BAKER).parent), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=CREATE_NO_WINDOW,
        )
        for line in self.proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            m = PROGRESS_RE.search(line)
            if m:
                self.state["render_done"] = int(m.group(1))
                self.state["render_total"] = int(m.group(2))
                try:
                    self._on_rendered(m.group(4), int(m.group(5)), order)
                except Exception:  # noqa: BLE001 - telemetry must never break a bake
                    pass
            self.log(line)
            self._persist_state()
        rc = self.proc.wait()
        self.proc = None
        if rc != 0 and not self.cancel_requested:
            self.log(f"baker exited with code {rc}")
            self._clear_active_pips("queued")
            return False
        self._clear_active_pips("queued")
        self.state["current_item"] = None
        self.log(f"baker finished (exit {rc})")
        return True

    def _on_rendered(self, iid: str, k: int, order: list) -> None:
        """Baker logs [n/N] after a sprite is written: mark it rendered and
        make the next not-yet-rendered sprite the active one."""
        pid = self._pip_id(iid, k)
        p = self._find_pip(pid)
        if p is None:
            p = {"id": pid, "status": "queued", "score": None}
            self._pips().append(p)
            order.append(pid)
        if p.get("status") != "scored":
            p["status"] = "rendered"
        self._clear_active_pips("queued")
        nxt = None
        if pid in order:
            seq = order[order.index(pid) + 1:] + order[:order.index(pid)]
            for cand in seq:  # earliest queued sprite after pid, manifest order
                q = self._find_pip(cand)
                if q is not None and q.get("status") == "queued":
                    nxt = q
                    break
        if nxt is None:
            nxt = next((q for q in self._pips() if q.get("status") == "queued"), None)
        if nxt is not None and self.state["render_done"] < (self.state.get("render_total") or 0):
            nxt["status"] = "active"
            self.state["current_item"] = nxt["id"]
        else:
            self.state["current_item"] = None
        self._update_rate(self.state["render_done"], self.state.get("render_total") or 0)

    def _restart_llama_stage(self) -> None:
        self.set_stage("starting_qwen")
        if not llama_pids():
            self.log("starting llama-server via D:\\LLM\\start-qwen4.ps1")
            try:
                start_llama()
            except Exception as exc:  # noqa: BLE001
                self.log(f"failed to launch start-qwen4.ps1: {exc}")
        ok = wait_llama_health(timeout=600.0 if self.stopped_llama else 300.0)
        if ok:
            self.log("llama-server healthy")
        else:
            self.log("WARNING: llama-server did not become healthy in time")
        self._persist_state()

    def _remote_llm_ready_stage(self) -> None:
        """Monolith path: do not touch Alienware llama-server; just note
        whether the remote LLM answers /health before QA."""
        llm_url = self._llm_url()
        self.set_stage("starting_qwen")
        info = check_llm_health(self.state.get("llm_target"), llm_url, timeout=3.0)
        self.log("remote LLM: not restarting Alienware llama-server "
                 "(QA runs on " + llm_url + ")")
        if info.get("ok"):
            self.log(f"remote LLM healthy: {info.get('message')}")
        else:
            self.log(f"WARNING: remote LLM {llm_url}: {info.get('message')}")
        self._persist_state()

    def _qa_stage(self, run_dir: Path, entries: list) -> None:
        self.set_stage("visual_qa")
        out_dir = run_dir / "output"
        results_path = run_dir / "results.json"
        results = []
        jobs = []
        for e in entries:
            for k in range(self.state["variants"]):
                jobs.append((e, k))
        self.state["qa_total"] = len(jobs)
        self.log(f"QA: {len(jobs)} sprites via {self._llm_url()}")
        for n, (e, k) in enumerate(jobs, 1):
            if self.cancel_requested:
                return
            cat, iid = e["category"], e["id"]
            pid = self._pip_id(iid, k)
            qp = self._find_pip(pid)
            if qp is None:
                qp = {"id": pid, "status": "queued", "score": None}
                self._pips().append(qp)
            prev_status = qp.get("status")
            qp["status"] = "active"
            self.state["current_item"] = pid
            self._persist_state()
            snapped = out_dir / "snapped" / cat / f"{iid}_v{k}.png"
            banded = out_dir / "banded" / cat / f"{iid}_v{k}.png"
            rec = {
                "run_id": self.state["run_id"],
                "id": iid, "name": e.get("name", iid), "category": cat,
                "variant": k,
                "description": e.get("description") or e["sdxl_prompt"],
                "sdxl_prompt": e["sdxl_prompt"],
                "image": f"media/{self.state['run_id']}/snapped/{cat}/{iid}_v{k}.png",
                "banded_image": (f"media/{self.state['run_id']}/banded/{cat}/{iid}_v{k}.png"
                                 if banded.exists() else None),
                "scores": None, "error": None,
            }
            if not snapped.exists():
                rec["error"] = "snapped PNG missing (render skipped or failed)"
                self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k}: {rec['error']}")
            else:
                try:
                    img = qa.prepare_qa_image(snapped)
                    uri = qa.image_to_data_uri(img)
                    text = qa.ask_qwen_score(rec["description"], uri,
                                             base_url=self._llm_url())
                    rec["scores"] = qa.parse_scores(text)
                    self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k} "
                             f"overall={rec['scores']['overall']} "
                             f"pass={rec['scores']['pass_flag']}")
                except Exception as exc:  # noqa: BLE001 - per-sprite isolation
                    rec["error"] = f"QA failed: {exc}"
                    self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k}: {rec['error']}")
            if rec["scores"] is not None:
                self._record_score(pid, rec["scores"])
            else:
                qp["status"] = "rendered" if prev_status in ("rendered", "active", "scored") and snapped.exists() else (prev_status if prev_status != "active" else "queued")
            results.append(rec)
            self.state["qa_done"] = n
            self._update_rate(n, len(jobs))
            write_json_atomic(results_path, results)
            self._persist_state()

    def busy(self) -> bool:
        return bool(self.thread and self.thread.is_alive())


MANAGER = RunManager()


def list_runs(runs_dir=None) -> list:
    """Past + current runs, newest first. Defaults to the harness runs dir."""
    out = []
    runs_dir = Path(runs_dir) if runs_dir is not None else RUNS_DIR
    if not runs_dir.exists():
        return out
    for d in sorted(runs_dir.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        state = {}
        sp = d / "state.json"
        if sp.exists():
            try:
                state = json.loads(sp.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        rp = d / "results.json"
        n_results = 0
        if rp.exists():
            try:
                n_results = len(json.loads(rp.read_text(encoding="utf-8")))
            except json.JSONDecodeError:
                pass
        out.append({
            "run_id": d.name,
            "stage": state.get("stage", "unknown"),
            "created": state.get("created", d.name),
            "source": state.get("source", ""),
            "n_results": n_results,
        })
    return out


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("usage: python runner.py <source-file> [variants] [--no-rewrite] [--monolith]")
        sys.exit(1)
    src = sys.argv[1]
    var = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 2
    rw = "--no-rewrite" not in sys.argv
    lt = "monolith" if "--monolith" in sys.argv else DEFAULT_LLM_TARGET
    rid = MANAGER.start(src, variants=var, rewrite=rw, llm_target=lt)
    print(f"started run {rid}")
    while MANAGER.busy():
        time.sleep(1.0)
    print(json.dumps(MANAGER.snapshot(), indent=2))