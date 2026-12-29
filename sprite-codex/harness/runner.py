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
import queue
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
import notify
import parser as desc_parser
import prompts
import qa
import lineage
import comfy_backend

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
# Seconds to let the driver reclaim ComfyUI VRAM after /free before SDXL loads.
SDXL_VRAM_SETTLE_S = 2.0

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

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_IEND = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"


def png_is_complete(path: Path) -> bool:
    """True when path is a fully written PNG (signature + trailing IEND).

    bake_art.py saves the snapped PNG before printing its [n/N] line, but we
    still verify the file so a half-written PNG is never sent to QA."""
    try:
        if not path.is_file() or path.stat().st_size < 20:
            return False
        with open(path, "rb") as f:
            if f.read(8) != PNG_SIGNATURE:
                return False
            f.seek(-12, 2)
            return f.read(12) == PNG_IEND
    except OSError:
        return False


def wait_png_complete(path: Path, timeout: float = 5.0) -> bool:
    """Wait briefly (up to timeout seconds) for a PNG to be fully flushed."""
    if not path.is_file():
        # bake_art.py logs [n/N] only after saving; a missing file means the
        # sprite was not written (or is elsewhere). Never stall the render loop.
        return False
    deadline = time.time() + timeout
    while True:
        if png_is_complete(path):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.2)

# ---------------------------------------------------------------- run manager

def _structured_spec(e: dict):
    """Structured concept attributes carried on an entry, or None."""
    keys = ("colors", "materials", "silhouette_pose", "features_parts", "props_motifs")
    if any(prompts._flat(e.get(k)) for k in keys):
        return {k: e.get(k) for k in keys + ("name", "category", "description") if e.get(k)}
    return None


def _spec_kw(spec) -> dict:
    """Pass structured_spec only when present (keeps older call signatures valid)."""
    return {"structured_spec": spec} if spec else {}


def _nonempty(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def select_entries(entries: list, ids) -> list:
    """Keep only the entries whose id appears in `ids`, in file order.

    `ids` may be None or an empty list (meaning: all entries). Duplicate or
    unknown-but-present ids are tolerated (a missing entry is simply not
    repeated). Raises ValueError listing the unknown ids.
    """
    if not ids:
        return list(entries)
    wanted = [str(x).strip() for x in ids if str(x).strip()]
    if not wanted:
        return list(entries)
    known = {str(e.get("id")) for e in entries}
    unknown = [w for w in wanted if w not in known]
    if unknown:
        # de-duplicate the list for a clean error message, keep order
        seen, uniq = set(), []
        for w in unknown:
            if w not in seen:
                seen.add(w)
                uniq.append(w)
        raise ValueError("unknown entry id(s): " + ", ".join(uniq))
    chosen = set(wanted)
    return [e for e in entries if str(e.get("id")) in chosen]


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
        self._tile_meta = {}        # f"{cat}/{iid}_v{k}" -> {render_mode, crop}
        self._qa_lock = threading.RLock()   # guards results list + QA counters
        self._parallel = None       # parallel remote-QA session (or None)
        self._notify_sent = False   # SH5: completion notice already sent?
        self.state = {"run_id": None, "stage": "idle", "log": []}
        self._log = deque(maxlen=400)
        self.recover_interrupted_runs()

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
        if stage in ("done", "failed", "cancelled"):
            self._maybe_notify(stage)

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
              llm_url: str | None = None, generator: str | None = None,
              entry_ids: list | None = None, notify: bool = False) -> str:
        """Start a run. entry_ids: optional subset of entry ids to run
        (empty/None means all entries); order follows the source file.
        notify: send one completion notice when the run ends (SH5)."""
        llm_target, llm_url = resolve_llm(llm_target, llm_url)
        generator = comfy_backend.normalize_generator(generator)
        entry_ids = [str(x) for x in entry_ids if str(x).strip()] if entry_ids else None
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError("a run is already in progress")
            self.cancel_requested = False
            self.stopped_llama = False
            self._parallel = None
            self._notify_sent = False
            rid = self._new_run_id()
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
                "entry_ids": entry_ids,
                "notify": bool(notify),
                "llm_target": llm_target,
                "llm_url": llm_url,
                "generator": generator,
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
                "parallel_qa": False,
                "mode": "batch",
            }
            self._scores = []
            self._tile_meta = {}
            self._refine_entries = None
            self.log(f"run {rid} started from {source}")
            self.log(f"Generator: {comfy_backend.GENERATOR_LABELS.get(generator, generator)}")
            self.log(f"LLM: {LLM_LABELS.get(llm_target, llm_target)} at {llm_url}"
                     + (" (Alienware llama-server will not be restarted)"
                        if is_remote_llm(llm_target, llm_url) else ""))
            self._persist_state()
            self.thread = threading.Thread(target=self._pipeline,
                                           args=(str(source), run_dir), daemon=True)
            self.thread.start()
            return rid

    def _new_run_id(self) -> str:
        base = datetime.now().strftime("%Y%m%d_%H%M%S")
        rid, n = base, 1
        while (self.runs_dir / rid).exists():
            n += 1
            rid = f"{base}_{n}"
        return rid

    def lineage_store(self):
        return lineage.get_store(self.runs_dir)

    def _record_lineage(self, rec: dict, entry: dict | None = None) -> None:
        """Append one QA result to runs/pool.json (never raises)."""
        try:
            rid = self.state.get("run_id")
            if rid and isinstance(rec, dict):
                self.lineage_store().record_result(rid, rec, entry)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] lineage ingest skipped: {exc}", file=sys.stderr, flush=True)

    def start_refinement(self, sprite_ids=None, variants: int = 2, size=(64, 64),
                         llm_target: str = DEFAULT_LLM_TARGET,
                         llm_url: str | None = None, generator: str | None = None,
                         instance_ids=None) -> str:
        """Start a refinement loop over the sprite INSTANCES marked 'loop' in
        pool.json (or the explicit instance_ids / short_ids, minus
        final/dropped ones). Only the targeted instances are refined. 

        Raises ValueError when nothing is selected, RuntimeError when busy."""
        llm_target, llm_url = resolve_llm(llm_target, llm_url)
        generator = comfy_backend.normalize_generator(generator)
        if instance_ids is not None:
            sprite_ids = instance_ids
        if sprite_ids is not None:
            if isinstance(sprite_ids, str):
                sprite_ids = [sprite_ids]
            sprite_ids = [str(x) for x in sprite_ids if str(x).strip()]
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise RuntimeError("a run is already in progress")
            entries = self.lineage_store().loop_candidates(sprite_ids or None)
            if not entries:
                raise ValueError("no sprites are marked for the refinement loop")
            self.cancel_requested = False
            self.stopped_llama = False
            self._parallel = None
            self._notify_sent = False
            rid = self._new_run_id()
            run_dir = self.runs_dir / rid
            run_dir.mkdir(parents=True, exist_ok=True)
            self._log.clear()
            self.proc = None
            self._refine_entries = entries
            ids = [e["parent_instance_id"] for e in entries]
            self.state_loop_short = [e.get("parent_short_id") for e in entries]
            self.state = {
                "run_id": rid,
                "stage": "preparing_prompts",
                "source": "pool:refinement",
                "mode": "refine",
                "loop_count": len(entries),
                "loop_ids": ids,
                "loop_short_ids": list(self.state_loop_short),
                "loop_instances": [
                    {"instance_id": e["parent_instance_id"],
                     "short_id": e.get("parent_short_id"),
                     "base_id": e.get("base_id"),
                     "entry_id": e["id"],
                     "generation": e.get("parent_gen")}
                    for e in entries],
                "variants": int(variants),
                "size": [int(size[0]), int(size[1])],
                "rewrite": True,
                "notify": False,
                "llm_target": llm_target,
                "llm_url": llm_url,
                "generator": generator,
                "created": datetime.now().isoformat(timespec="seconds"),
                "render_done": 0, "render_total": 0,
                "qa_done": 0, "qa_total": 0,
                "error": None,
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
                "parallel_qa": False,
            }
            self._scores = []
            self._tile_meta = {}
            self.log(f"refinement loop {rid} started for {len(entries)} sprite instance(s): "
                     + ", ".join(
                         f"{e.get('parent_short_id') or e['parent_instance_id']} "
                         f"{e.get('parent_sprite_id') or e['id']} (Gen {e['parent_gen']} -> Gen {e['generation']})"
                         for e in entries))
            self.log(f"Generator: {comfy_backend.GENERATOR_LABELS.get(generator, generator)}")
            self.log(f"LLM: {LLM_LABELS.get(llm_target, llm_target)} at {llm_url}"
                     + (" (Alienware llama-server will not be restarted)"
                        if is_remote_llm(llm_target, llm_url) else ""))
            self._persist_state()
            self.thread = threading.Thread(target=self._pipeline,
                                           args=("pool:refinement", run_dir), daemon=True)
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
            par = None
            comfy = self._generator() == comfy_backend.GENERATOR_COMFY
            try:
                self._stop_llama_stage()
                par = self._maybe_start_parallel_qa(run_dir, entries)
                if comfy:
                    bake_ok = self._render_comfy_stage(run_dir, entries)
                else:
                    bake_ok = self._render_stage(run_dir, entries)
            finally:
                if par is not None:
                    self._finish_parallel_qa(par, bake_ok)
                if comfy and not self._remote_llm():
                    # Local LLM mode: release ComfyUI's VRAM before the local
                    # llama-server (Qwen4 QA) starts, so they never contend.
                    self._free_comfy_stage()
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
                self.state["error"] = self.state.get("render_error") or "baker failed; see log"
                self.log("run FAILED during rendering")
                self._persist_state()
                self._maybe_notify("failed")
                return
            if par is not None:
                self._qa_catchup_stage(run_dir, entries, par)
            else:
                self._qa_stage(run_dir, entries)
            if self.cancel_requested:
                self._finish_cancelled()
                return
            self.set_stage("done")
            self.log("run complete")
            self._finish_refinement_loop()
            self._persist_state()
        except Exception as exc:  # noqa: BLE001
            self.state["stage"] = "failed"
            self._mark_terminal()
            self.state["error"] = str(exc)
            self.log(f"run FAILED: {exc}")
            try:
                if self._parallel is not None:
                    self._finish_parallel_qa(self._parallel, False)
            except Exception:  # noqa: BLE001
                pass
            self.log(traceback.format_exc(limit=4))
            try:
                if (self.stopped_llama and not llama_pids()
                        and not self._remote_llm()):
                    start_llama()
            except Exception:  # noqa: BLE001
                pass
            self._persist_state()
            self._maybe_notify("failed")

    def _finish_refinement_loop(self) -> None:
        """Refinement run finished: backfill pool, then move the looped
        sprites back to 'unreviewed' so they show 'Gen N - Ready to review'."""
        if self.state.get("mode") != "refine":
            return
        try:
            store = self.lineage_store()
            store.backfill()
            store.finish_loop(self.state.get("loop_ids") or [], self.state.get("run_id"))
            self.log("refinement loop finished; sprites are ready to review "
                     "(Loop again, Final, or Drop)")
        except Exception as exc:  # noqa: BLE001
            self.log(f"WARNING: could not update pool after refinement: {exc}")

    def _finish_cancelled(self) -> None:
        self.state["stage"] = "cancelled"
        self._mark_terminal()
        self.log("run cancelled (llama-server restored)" if not llama_pids()
                 else "run cancelled")
        self._persist_state()
        self._maybe_notify("cancelled")
    def _mark_terminal(self) -> None:
        """failed/cancelled: clear the active sprite and freeze elapsed."""
        self.state["current_item"] = None
        self.state["eta_seconds"] = None
        self._clear_active_pips("queued")
        if not self.state.get("finished_at"):
            self.state["finished_at"] = time.time()

    def _maybe_notify(self, stage: str | None = None) -> None:
        """SH5: send at most one completion notice for the current run when
        it was started with notify set. Never fails the run; notification
        errors are logged generically (no URL, topic or secret)."""
        if self._notify_sent or not self.state.get("notify"):
            return
        stage = stage or self.state.get("stage")
        if stage not in ("done", "failed", "cancelled"):
            return
        self._notify_sent = True
        try:
            notify.send_run_end(self.state, stage=stage, log=self.log)
        except Exception as exc:  # noqa: BLE001 - defensive; send_run_end never raises
            print(f"[warn] completion notification failed: {type(exc).__name__}",
                  file=sys.stderr, flush=True)

    def _remote_llm(self) -> bool:
        return is_remote_llm(self.state.get("llm_target", DEFAULT_LLM_TARGET),
                             self.state.get("llm_url"))

    def _llm_url(self) -> str:
        return self.state.get("llm_url") or LLM_TARGETS[DEFAULT_LLM_TARGET]

    def _generator(self) -> str:
        try:
            return comfy_backend.normalize_generator(self.state.get("generator"))
        except ValueError:
            return comfy_backend.DEFAULT_GENERATOR

    def _free_comfy_stage(self) -> None:
        try:
            if comfy_backend.check_comfy_health(timeout=1.5).get("ok"):
                ok = comfy_backend.free_comfy_vram()
                self.log("ComfyUI VRAM released before local Qwen QA" if ok
                         else "WARNING: ComfyUI /free did not succeed")
                stopped = comfy_backend.stop_comfy()
                if stopped:
                    self.log(f"stopped ComfyUI PID {stopped} so local Qwen runs at full speed")
                else:
                    self.log("WARNING: could not stop ComfyUI; local Qwen QA may be slow")
        except Exception as exc:  # noqa: BLE001
            self.log(f"WARNING: could not free ComfyUI VRAM: {exc}")

    def recover_interrupted_runs(self) -> list:
        """Startup cleanup: a run whose state.json is still in a non-terminal
        stage but has no live pipeline (the harness or its baker was killed
        mid-flight) is marked failed, so the UI and /api/runs come up clean
        instead of showing a run stuck in 'rendering' forever."""
        recovered = []
        try:
            dirs = sorted(d for d in self.runs_dir.iterdir() if d.is_dir())
        except OSError:
            return recovered
        for d in dirs:
            sp = d / "state.json"
            if not sp.exists():
                continue
            try:
                state = json.loads(sp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(state, dict):
                continue
            stage = state.get("stage")
            if not stage or stage in _TERMINAL_STAGES:
                continue
            state["stage"] = "failed"
            state["interrupted"] = True
            state["interrupted_stage"] = stage
            state["error"] = (f"interrupted: harness stopped while the run was in "
                             f"'{stage}'")
            state["current_item"] = None
            state["eta_seconds"] = None
            if not state.get("finished_at"):
                state["finished_at"] = time.time()
            for pip in state.get("sprite_pips") or []:
                if isinstance(pip, dict) and pip.get("status") == "active":
                    pip["status"] = "queued"
            log = state.get("log")
            if isinstance(log, list):
                log.append(f"[{self._now()}] run marked failed on harness startup "
                           f"(interrupted in '{stage}')")
            try:
                write_json_atomic(sp, state)
                recovered.append(d.name)
                if state.get("notify"):
                    # SH5: an interrupted run that asked to be notified gets
                    # its (single) completion notice now. Never fails startup.
                    try:
                        notify.send_run_end(
                            state, stage="failed",
                            log=(lambda m: print(f"[harness] {m}", flush=True)))
                    except Exception:  # noqa: BLE001
                        pass
            except OSError as exc:
                print(f"[warn] could not mark interrupted run {d.name}: {exc}",
                      file=sys.stderr, flush=True)
        if recovered:
            print(f"[harness] marked {len(recovered)} interrupted run(s) failed: "
                  + ", ".join(recovered), flush=True)
        return recovered

    def _free_comfy_before_sdxl(self) -> None:
        """SDXL (bake_art.py) needs most of the 12 GB card. If ComfyUI is up
        and still holding FLUX.2 weights from an earlier run, unload them
        first; otherwise the two contend for VRAM and SDXL stalls under WDDM
        paging. Silently skipped when ComfyUI is not running."""
        try:
            if not comfy_backend.check_comfy_health(timeout=1.5).get("ok"):
                return
            ok = comfy_backend.free_comfy_vram()
            if ok:
                self.log("ComfyUI VRAM released before SDXL render")
                time.sleep(SDXL_VRAM_SETTLE_S)
            else:
                self.log("WARNING: ComfyUI /free did not succeed before SDXL render")
        except Exception as exc:  # noqa: BLE001 - never block SDXL on ComfyUI
            self.log(f"WARNING: could not free ComfyUI VRAM before SDXL: {exc}")

    def _prepare(self, source: str, run_dir: Path) -> list:
        if self.state.get("mode") == "refine":
            return self._prepare_refinement(run_dir)
        self.set_stage("preparing_prompts")
        raw = desc_parser.parse_file(source)
        if not raw:
            raise ValueError(f"no sprite descriptions found in {source}")
        entries = desc_parser.normalize_all(raw)
        subset = self.state.get("entry_ids")
        if subset:
            entries = select_entries(entries, subset)
            self.log(f"subset selected: running {len(entries)} of the entries in the source")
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

        flux = self._generator() == comfy_backend.GENERATOR_COMFY
        if flux:
            self.log("FLUX.2 klein prompt path: rich natural-language prompts, no 77-token CLIP trim")

        for n, e in enumerate(entries, 1):
            if self.cancel_requested:
                break
            self.state["current_item"] = e["id"]
            self._set_entry_pips(e["id"], "active", only_if=("queued",))
            self._persist_state()
            spec = _structured_spec(e)
            if flux:
                pre = _nonempty(e.get("flux_prompt"))
                # Pre-optimized FLUX prompt (e.g. from Concepts) is used as-is
                # unless the caller explicitly asked to rewrite it.
                if pre and not self.state.get("rewrite"):
                    e["sdxl_prompt"] = pre
                    self.log(f"  {e['id']}: using pre-optimized FLUX.2 prompt")
                elif do_rewrite:
                    src = e.get("description") or e["sdxl_prompt"]
                    rewritten = prompts.rewrite_prompt(
                        src, base_url=llm_url, generator=comfy_backend.GENERATOR_COMFY,
                        **_spec_kw(spec))
                    if rewritten:
                        e["sdxl_prompt"] = rewritten
                        self.log(f"  {e['id']}: rewritten for FLUX.2")
                    else:
                        e["sdxl_prompt"] = pre or e["sdxl_prompt"]
                        self.log(f"  {e['id']}: rewrite failed, keeping source text")
                else:
                    e["sdxl_prompt"] = pre or e["sdxl_prompt"]
                e["sdxl_prompt"] = prompts.cap_flux_prompt(e["sdxl_prompt"])
                e["flux_prompt"] = e["sdxl_prompt"]
                e["prompt_generator"] = comfy_backend.GENERATOR_COMFY
            else:
                if do_rewrite:
                    rewritten = prompts.rewrite_prompt(e["sdxl_prompt"], base_url=llm_url,
                                                       **_spec_kw(spec))
                    if rewritten:
                        rewritten = clip_trim.strip_style_boilerplate(rewritten)
                    if rewritten:
                        e["sdxl_prompt"] = rewritten
                        self.log(f"  {e['id']}: rewritten")
                    else:
                        self.log(f"  {e['id']}: rewrite failed, keeping source text")
                e["sdxl_prompt"] = clip_trim.trim_prompt(e["sdxl_prompt"])
                e["prompt_generator"] = comfy_backend.GENERATOR_SDXL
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
            generator=self._generator(),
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

    def _prepare_refinement(self, run_dir: Path) -> list:
        """Refine mode: ask the selected LLM to improve each looped sprite's
        previous SDXL prompt using its QA scores/notes + optional user note."""
        self.set_stage("preparing_prompts")
        entries = [dict(e) for e in (self._refine_entries or [])]
        if not entries:
            raise ValueError("no sprites are marked for the refinement loop")
        self.state["prep_total"] = len(entries)
        self.state["prep_done"] = 0
        self._init_pips(entries)
        self._persist_state()

        llm_url = self._llm_url()
        llm_name = LLM_LABELS.get(self.state.get("llm_target"), llm_url)
        up = prompts.llama_is_up(base_url=llm_url)
        if up:
            self.log(f"refining prompts from QA feedback with Qwen on {llm_name} ({llm_url})")
        else:
            self.log(f"Qwen on {llm_name} ({llm_url}) not up; keeping previous prompts")
        flux = self._generator() == comfy_backend.GENERATOR_COMFY
        if flux:
            self.log("FLUX.2 klein refinement: rich natural-language prompts, no 77-token CLIP trim")

        for n, e in enumerate(entries, 1):
            if self.cancel_requested:
                break
            self.state["current_item"] = e["id"]
            self._set_entry_pips(e["id"], "active", only_if=("queued",))
            self._persist_state()
            prev = e.get("previous_prompt") or e.get("sdxl_prompt") or ""
            gen = e.get("generation")
            spec = _structured_spec(e)
            if up:
                if flux:
                    refined = prompts.refine_prompt(
                        e.get("description") or "", prev, e.get("previous_qa") or {},
                        user_note=e.get("user_note") or "", base_url=llm_url,
                        generator=comfy_backend.GENERATOR_COMFY, **_spec_kw(spec))
                else:
                    refined = prompts.refine_prompt(
                        e.get("description") or "", prev, e.get("previous_qa") or {},
                        user_note=e.get("user_note") or "", base_url=llm_url,
                        **_spec_kw(spec))
                    refined = clip_trim.strip_style_boilerplate(refined) if refined else ""
                if refined and refined.strip() != prev.strip():
                    e["sdxl_prompt"] = refined
                    e["refinement_note"] = "refined from QA feedback"
                    self.log(f"  {e.get('parent_short_id') or ''} {e['id']} (Gen {gen}): refined from QA feedback")
                elif refined:
                    e["sdxl_prompt"] = refined
                    e["refinement_note"] = "refined from QA feedback (unchanged)"
                    self.log(f"  {e.get('parent_short_id') or ''} {e['id']} (Gen {gen}): refined from QA feedback (unchanged)")
                else:
                    e["sdxl_prompt"] = prev
                    e["refinement_note"] = "refinement failed; kept previous prompt"
                    self.log(f"  {e.get('parent_short_id') or ''} {e['id']} (Gen {gen}): refinement failed, keeping previous prompt")
            else:
                e["sdxl_prompt"] = prev
                e["refinement_note"] = "LLM offline; kept previous prompt"
            if flux:
                e["sdxl_prompt"] = prompts.cap_flux_prompt(e["sdxl_prompt"])
                e["flux_prompt"] = e["sdxl_prompt"]
                e["prompt_generator"] = comfy_backend.GENERATOR_COMFY
            else:
                e["sdxl_prompt"] = clip_trim.trim_prompt(e["sdxl_prompt"])
                e["prompt_generator"] = comfy_backend.GENERATOR_SDXL
            self._set_entry_pips(e["id"], "queued", only_if=("active",))
            self.state["prep_done"] = n
            self._update_rate(n, len(entries))
            self._persist_state()
        self.state["current_item"] = None
        write_json_atomic(run_dir / "entries.json", entries)

        # New seeds per generation so an unchanged prompt still yields a new take.
        gen_offset = max(int(e.get("generation") or 2) for e in entries) - 1
        manifest = manifest_builder.build_manifest(
            entries,
            size=tuple(self.state["size"]),
            variants=self.state["variants"],
            base_seed=manifest_builder.DEFAULT_BASE_SEED + 1000 * gen_offset,
            generator=self._generator(),
        )
        manifest_path = run_dir / "manifest.json"
        manifest_builder.write_manifest(manifest, manifest_path)
        self.state["manifest"] = str(manifest_path)
        self.state["render_total"] = len(entries) * self.state["variants"]
        self.state["qa_total"] = self.state["render_total"]
        self._persist_state()
        self.log(f"manifest ready: {len(manifest['items'])} items x "
                 f"{self.state['variants']} variants (refinement)")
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
        self._free_comfy_before_sdxl()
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
                if self._parallel is not None:
                    try:
                        self._parallel_on_rendered(self._parallel, m.group(3),
                                                   m.group(4), int(m.group(5)))
                    except Exception as exc:  # noqa: BLE001
                        self.log(f"parallel QA enqueue skipped: {exc}")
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
        if rc == 0:
            self._retile_sdxl_outputs(run_dir, entries)
        return True

    def _retile_sdxl_outputs(self, run_dir: Path, entries: list) -> None:
        """SH3: bake_art.py always cuts out and snaps (and is never edited).
        For tile/backdrop entries, re-derive the outputs inside this clone
        from the raw frames bake_art.py saved (output/raw/<cat>/<id>_v<k>.png):
        fully opaque, no background removal, no crop, no transparent padding.
        Snapshots, cutouts and banded siblings of tile entries are overwritten
        so no transparent version survives. Non-tile entries are untouched."""
        out_dir = run_dir / "output"
        variants = int(self.state.get("variants") or 1)
        n = 0
        for e in entries:
            mode = e.get("render_mode")
            if not comfy_backend.is_tile_render_mode(mode):
                continue
            cat, iid = e["category"], e["id"]
            size = tuple(e.get("size") or self.state.get("size") or (64, 64))
            for k in range(variants):
                key = f"{cat}/{iid}_v{k}"
                raw_path = out_dir / "raw" / cat / f"{iid}_v{k}.png"
                snapped = out_dir / "snapped" / cat / f"{iid}_v{k}.png"
                if not raw_path.is_file():
                    self.log(f"tile re-derive skipped for {key}: raw frame missing")
                    continue
                try:
                    from PIL import Image
                    img = Image.open(raw_path)
                    img.load()
                    if str(mode).strip().lower() == comfy_backend.RENDER_MODE_TILE:
                        out_img, crop = comfy_backend.postprocess_tile(img, size=size), None
                    else:
                        out_img, crop = comfy_backend.postprocess_backdrop(img, size=size)
                    snapped.parent.mkdir(parents=True, exist_ok=True)
                    out_img.save(snapped)
                    # keep the bake layout consistent: the cutout sibling is
                    # the opaque frame itself, banded is derived from it.
                    cut_path = out_dir / "cutout" / cat / f"{iid}_v{k}.png"
                    cut_path.parent.mkdir(parents=True, exist_ok=True)
                    out_img.save(cut_path)
                    band_path = out_dir / "banded" / cat / f"{iid}_v{k}.png"
                    band_path.parent.mkdir(parents=True, exist_ok=True)
                    comfy_backend.to_banded_gray(out_img).save(band_path)
                    self._tile_meta[key] = {"render_mode": str(mode).strip().lower(),
                                            "crop": crop}
                    n += 1
                    self.log(f"  tile re-derive: {key} -> opaque {size[0]}x{size[1]}"
                             + (f" (crop {crop['box']} of {crop['source']})" if crop else ""))
                except Exception as exc:  # noqa: BLE001 - never fail a bake over QA-side post
                    self.log(f"WARNING: tile re-derive failed for {key}: {exc}")
        if n:
            self.log(f"tile/backdrop mode: re-derived {n} opaque output(s) from raw frames")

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

    def _render_comfy_stage(self, run_dir: Path, entries: list) -> bool:
        """Render every planned sprite/variant with ComfyUI FLUX.2 klein 4B.

        Writes the same output layout as bake_art.py (raw/cutout/snapped/
        banded) and, in remote (Monolith) LLM mode, pushes each finished
        sprite into the parallel QA queue as soon as it is written."""
        self.state.pop("render_error", None)
        info = comfy_backend.ensure_comfy_running(log=self.log)
        if not info.get("ok"):
            self.state["render_error"] = "ComfyUI unavailable: " + str(info.get("message"))
            self.log(self.state["render_error"])
            return False
        self.log("ComfyUI ready: " + str(info.get("message"))
                 + (" (auto-started)" if info.get("started") else ""))
        if any(str(e.get("render_mode") or "").strip().lower() == comfy_backend.RENDER_MODE_TILE
               for e in entries):
            if comfy_backend.ensure_tile_nodes(log=self.log):
                self.log("seamless tile mode: per-step latent roll + wrap-around decode")
            else:
                self.log("WARNING: seamless tile nodes unavailable; tiles render without wrap")
        self.set_stage("rendering")
        order = [p["id"] for p in self._pips()]
        nxt = next((p for p in self._pips() if p.get("status") == "queued"), None)
        if nxt is not None:
            nxt["status"] = "active"
            self.state["current_item"] = nxt["id"]
        out_dir = run_dir / "output"
        try:
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.state["render_error"] = f"manifest unreadable: {exc}"
            self.log(self.state["render_error"])
            return False
        variants = int(self.state["variants"])
        by_id = {e["id"]: e for e in entries}
        jobs = []
        base_seed = int(manifest.get("base_seed", manifest_builder.DEFAULT_BASE_SEED))
        for idx, it in enumerate(manifest.get("items") or []):
            e = by_id.get(it.get("id"))
            if e is None:
                continue
            for k in range(variants):
                jobs.append((e, it, k, base_seed + idx * 100 + k))
        total = len(jobs)
        self.state["render_total"] = total
        self.state["render_done"] = 0
        self._persist_state()
        workflow = comfy_backend.load_workflow()
        index_path = out_dir / "index.json"
        try:
            index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
        except (OSError, json.JSONDecodeError):
            index = {}
        failures = 0
        done = 0
        for e, it, k, seed in jobs:
            if self.cancel_requested:
                break
            cat, iid = e["category"], e["id"]
            snapped = out_dir / "snapped" / cat / f"{iid}_v{k}.png"
            raw = out_dir / "raw" / cat / f"{iid}_v{k}.png"
            size = tuple(it.get("size") or self.state.get("size") or (64, 64))
            prompt = it.get("desc") or e.get("sdxl_prompt") or ""
            self.state["current_item"] = self._pip_id(iid, k)
            self._persist_state()
            try:
                meta = comfy_backend.render_sprite_comfy(
                    prompt, seed, snapped, raw_path=raw, size=size,
                    workflow=workflow,
                    render_mode=e.get("render_mode"),
                    cancel_check=lambda: self.cancel_requested)
            except Exception as exc:  # noqa: BLE001 - per-sprite isolation
                if self.cancel_requested:
                    break
                failures += 1
                self.log(f"FLUX.2 render failed for {cat}/{iid}_v{k}: {exc}")
                done += 1
                self.state["render_done"] = done
                self._persist_state()
                continue
            done += 1
            self.state["render_done"] = done
            try:
                self._on_rendered(iid, k, order)
            except Exception:  # noqa: BLE001
                pass
            if self._parallel is not None:
                try:
                    self._parallel_on_rendered(self._parallel, cat, iid, k)
                except Exception as exc:  # noqa: BLE001
                    self.log(f"parallel QA enqueue skipped: {exc}")
            index[f"{cat}/{iid}_v{k}"] = {
                "id": iid, "category": cat, "slot": it.get("slot") or cat,
                "size": [int(size[0]), int(size[1])], "variant": k, "seed": seed,
                "prompt": meta.get("prompt"), "generator": comfy_backend.GENERATOR_COMFY,
                "opaque_pixels": meta.get("opaque_pixels"),
            }
            if meta.get("render_mode"):
                index[f"{cat}/{iid}_v{k}"]["render_mode"] = meta["render_mode"]
                if meta.get("seamless"):
                    index[f"{cat}/{iid}_v{k}"]["seamless"] = True
                self._tile_meta[f"{cat}/{iid}_v{k}"] = {
                    "render_mode": meta["render_mode"], "crop": meta.get("crop")}
            if meta.get("crop"):
                index[f"{cat}/{iid}_v{k}"]["crop"] = meta["crop"]
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                write_json_atomic(index_path, index)
            except OSError:
                pass
            warn = "  WARNING: empty after background removal" if not meta.get("opaque_pixels") else ""
            self.log(f"[{done}/{total}] {cat}/{iid}_v{k} seed={seed} "
                     f"{meta.get('seconds')}s (FLUX.2){warn}")
            self._persist_state()
        self._clear_active_pips("queued")
        self.state["current_item"] = None
        if self.cancel_requested:
            self.log("FLUX.2 rendering cancelled")
            return True
        if failures and failures == total:
            self.state["render_error"] = "all FLUX.2 renders failed; see log"
            self.log(self.state["render_error"])
            return False
        self.log(f"FLUX.2 rendering finished ({done - failures}/{total} sprites)"
                 + (f", {failures} failed" if failures else ""))
        return True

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
            rec, snapped_exists = self._score_one(run_dir, e, k)
            if not snapped_exists:
                self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k}: {rec['error']}")
            elif rec["scores"] is not None:
                self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k} "
                         f"overall={rec['scores']['overall']} "
                         f"pass={rec['scores']['pass_flag']}")
            else:
                self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k}: {rec['error']}")
            if rec["scores"] is not None:
                self._record_score(pid, rec["scores"])
            else:
                qp["status"] = "rendered" if prev_status in ("rendered", "active", "scored") and snapped_exists else (prev_status if prev_status != "active" else "queued")
            results.append(rec)
            self._record_lineage(rec, e)
            self.state["qa_done"] = n
            self._update_rate(n, len(jobs))
            write_json_atomic(results_path, results)
            self._persist_state()

    def _score_one(self, run_dir: Path, e: dict, k: int) -> tuple:
        """Score one sprite with the selected LLM. Returns (record,
        snapped_exists). Never raises."""
        out_dir = run_dir / "output"
        cat, iid = e["category"], e["id"]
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
            "generator": self._generator(),
        }
        # Per-entry tile/backdrop metadata (SH3) on the result record.
        for key in ("render_mode", "asset_kind", "batch_group"):
            if e.get(key) is not None:
                rec[key] = e[key]
        tm = self._tile_meta.get(f"{cat}/{iid}_v{k}")
        if tm:
            if tm.get("crop"):
                rec["crop"] = tm["crop"]
            if rec.get("render_mode") is None and tm.get("render_mode"):
                rec["render_mode"] = tm["render_mode"]
        if e.get("generation") is not None:
            rec["generation"] = e.get("generation")
            rec["parent_gen"] = e.get("parent_gen")
            rec["parent_run_id"] = e.get("parent_run_id")
            rec["parent_variant"] = e.get("parent_variant")
            rec["refinement_note"] = e.get("refinement_note")
            rec["user_note"] = e.get("user_note") or None
        if e.get("base_id"):
            rec["base_id"] = e.get("base_id")
        if e.get("parent_instance_id"):
            rec["parent_instance_id"] = e.get("parent_instance_id")
        lineage.stamp_record_ids(rec, e, self.state.get("run_id"))
        snapped_exists = snapped.exists()
        if not snapped_exists:
            rec["error"] = "snapped PNG missing (render skipped or failed)"
        else:
            try:
                img = qa.prepare_qa_image(snapped)
                if str(e.get("render_mode") or "").strip().lower() == comfy_backend.RENDER_MODE_TILE:
                    img = qa.tile_repeat_preview(img)
                uri = qa.image_to_data_uri(img)
                # Tile/backdrop entries are intentionally opaque: score them
                # with the rubric that does not penalise missing transparency.
                kwargs = {}
                if comfy_backend.is_tile_render_mode(e.get("render_mode")):
                    frame = str(e.get("render_mode")).strip().lower() == comfy_backend.RENDER_MODE_FRAME
                    kwargs["opaque"] = qa.BACKDROP if frame else True
                text = qa.ask_qwen_score(rec["description"], uri,
                                         base_url=self._llm_url(), **kwargs)
                rec["scores"] = qa.parse_scores(text)
            except Exception as exc:  # noqa: BLE001 - per-sprite isolation
                rec["error"] = f"QA failed: {exc}"
        return rec, snapped_exists


    # -- parallel remote QA (Monolith / custom remote LLM) --------------------
    def _maybe_start_parallel_qa(self, run_dir: Path, entries: list):
        """Start the background remote-QA worker when the LLM is remote and
        reachable. Local mode stays strictly sequential (render all ->
        restart local llama-server -> QA all) so the 4070 SUPER never shares
        VRAM between SDXL and Qwen."""
        self.state["parallel_qa"] = False
        if not self._remote_llm() or self.cancel_requested:
            return None
        llm_url = self._llm_url()
        try:
            info = check_llm_health(self.state.get("llm_target"), llm_url, timeout=3.0)
        except Exception:  # noqa: BLE001
            info = {"ok": False}
        if not info.get("ok"):
            self.log(f"parallel QA not started: remote LLM {llm_url} not reachable; "
                     "QA will run after rendering")
            return None
        variants = int(self.state["variants"])
        total = len(entries) * variants
        by_key = {}
        for e in entries:
            for k in range(variants):
                by_key[(e["category"], e["id"], k)] = e
                by_key.setdefault((None, e["id"], k), e)
        par = {
            "queue": queue.Queue(),
            "queued_paths": set(),
            "results": [],
            "done_keys": set(),
            "discard": False,
            "finished": False,
            "run_dir": run_dir,
            "entries": entries,
            "by_key": by_key,
            "total": total,
            "thread": None,
        }
        self.state["parallel_qa"] = True
        self.state["qa_total"] = total
        self.state["qa_done"] = 0
        par["thread"] = threading.Thread(target=self._parallel_qa_worker,
                                        args=(par,), daemon=True,
                                        name="parallel-qa")
        par["thread"].start()
        self._parallel = par
        self.log(f"parallel QA enabled: finished sprites stream to {llm_url} "
                 "while SDXL renders on Alienware")
        return par

    def _enqueue_png(self, par: dict, cat: str, iid: str, k: int,
                     wait: float = 5.0) -> bool:
        path = par["run_dir"] / "output" / "snapped" / cat / f"{iid}_v{k}.png"
        key = str(path)
        with self._qa_lock:
            if key in par["queued_paths"] or par["discard"]:
                return False
        if not wait_png_complete(path, timeout=wait):
            return False
        with self._qa_lock:
            if key in par["queued_paths"] or par["discard"]:
                return False
            par["queued_paths"].add(key)
        par["queue"].put((cat, iid, k, path))
        return True

    def _parallel_on_rendered(self, par: dict, cat: str, iid: str, k: int) -> None:
        """bake_art.py prints [n/N] cat/id_vk only after the snapped (and
        banded) PNG is saved, so the file is complete by now; still verify."""
        e = par["by_key"].get((cat, iid, k)) or par["by_key"].get((None, iid, k))
        if e is None:
            return
        # SDXL: bake_art.py writes a cut-out snapped PNG first; tile/backdrop
        # outputs are only re-derived from the raw frame after the baker
        # exits (_retile_sdxl_outputs). Hold these back so parallel QA does
        # not score the cut-out version; the catch-up scan after rendering
        # queues them once they are opaque.
        if (self._generator() != comfy_backend.GENERATOR_COMFY
                and comfy_backend.is_tile_render_mode(e.get("render_mode"))):
            return
        self._enqueue_png(par, cat, iid, k)

    def _parallel_catchup_scan(self, par: dict) -> int:
        """Enqueue any rendered PNG that was not picked up from stdout."""
        n = 0
        variants = int(self.state["variants"])
        for e in par["entries"]:
            for k in range(variants):
                if self.cancel_requested:
                    return n
                if self._enqueue_png(par, e["category"], e["id"], k, wait=0.5):
                    n += 1
        if n:
            self.log(f"parallel QA catch-up: queued {n} sprite(s) missed from baker output")
        return n

    @staticmethod
    def _sort_results(results: list) -> None:
        results.sort(key=lambda r: (
            r.get("scores") is None,
            -(r["scores"]["overall"] if r.get("scores") else 0)))

    def _parallel_qa_worker(self, par: dict) -> None:
        q = par["queue"]
        while True:
            item = q.get()
            if item is None:
                return
            if par["discard"] or self.cancel_requested:
                continue  # drop unstarted items; keep draining until sentinel
            cat, iid, k, path = item
            e = par["by_key"].get((cat, iid, k)) or par["by_key"].get((None, iid, k))
            if e is None:
                continue
            pid = self._pip_id(iid, k)
            draining = self.state.get("stage") == "visual_qa"
            if draining:
                self.state["current_item"] = pid
            rec, _ = self._score_one(par["run_dir"], e, k)
            with self._qa_lock:
                par["results"].append(rec)
                par["done_keys"].add((iid, k))
                self._record_lineage(rec, e)
                self._sort_results(par["results"])
                n = len(par["results"])
                if rec["scores"] is not None:
                    self._record_score(pid, rec["scores"])
                else:
                    p = self._find_pip(pid)
                    if p is not None and p.get("status") != "scored":
                        p["status"] = "rendered"
                self.state["qa_done"] = n
                if self.state.get("stage") == "visual_qa":
                    self._update_rate(n, par["total"])
                snapshot = list(par["results"])
            try:
                write_json_atomic(par["run_dir"] / "results.json", snapshot)
            except OSError as exc:
                print(f"[warn] could not persist results.json: {exc}",
                      file=sys.stderr, flush=True)
            if rec["scores"] is not None:
                self.log(f"QA [{n}/{par['total']}] {iid}_v{k}: "
                         f"{rec['scores']['overall']}/10")
            else:
                self.log(f"QA [{n}/{par['total']}] {iid}_v{k}: {rec['error']}")

    def _parallel_pending(self, par: dict) -> int:
        with self._qa_lock:
            return max(0, len(par["queued_paths"]) - len(par["results"]))

    def _finish_parallel_qa(self, par: dict, bake_ok: bool) -> None:
        """After the baker exits: catch-up scan, stop the worker, join it."""
        if par.get("finished"):
            return
        par["finished"] = True
        th = par["thread"]
        cancelled = self.cancel_requested
        if bake_ok and not cancelled:
            self._parallel_catchup_scan(par)
            pending = self._parallel_pending(par)
            if th is not None and th.is_alive() and (pending or not par["queue"].empty()):
                self.set_stage("visual_qa")
                self.log(f"rendering finished; waiting for remote QA to drain "
                         f"({pending} sprite(s) left)")
        else:
            par["discard"] = True
            q = par["queue"]
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
        par["queue"].put(None)
        if th is not None:
            while th.is_alive():
                th.join(timeout=0.5)
                if self.cancel_requested and not par["discard"]:
                    par["discard"] = True
        if cancelled or self.cancel_requested:
            self.log("parallel QA worker stopped")
        self._parallel = None

    def _qa_catchup_stage(self, run_dir: Path, entries: list, par: dict) -> None:
        """Post-render QA for sprites the parallel worker did not score
        (missed PNG, or a remote LLM error). Keeps already-scored results."""
        jobs = [(e, k) for e in entries for k in range(self.state["variants"])]
        with self._qa_lock:
            results = list(par["results"])
            done = set(par["done_keys"])
        failed = {(r["id"], r["variant"]) for r in results
                  if r.get("scores") is None
                  and str(r.get("error") or "").startswith("QA failed")}
        todo = [(e, k) for e, k in jobs
                if (e["id"], k) not in done or (e["id"], k) in failed]
        if not todo:
            self.state["qa_done"] = len(results)
            self.state["current_item"] = None
            self.log(f"QA complete in parallel: {len(results)}/{len(jobs)} sprites "
                     f"handled on {self._llm_url()}")
            self._persist_state()
            return
        self.set_stage("visual_qa")
        self.state["qa_total"] = len(jobs)
        self.log(f"QA catch-up: {len(todo)} sprite(s) not scored in parallel, via "
                 f"{self._llm_url()}")
        for e, k in todo:
            if self.cancel_requested:
                return
            iid = e["id"]
            pid = self._pip_id(iid, k)
            qp = self._find_pip(pid)
            if qp is not None and qp.get("status") != "scored":
                qp["status"] = "active"
            self.state["current_item"] = pid
            self._persist_state()
            rec, snapped_exists = self._score_one(run_dir, e, k)
            with self._qa_lock:
                results = [r for r in results
                           if not (r["id"] == iid and r["variant"] == k)]
                results.append(rec)
                self._sort_results(results)
                par["results"] = results
                snapshot = list(results)
            self._record_lineage(rec, e)
            if rec["scores"] is not None:
                self._record_score(pid, rec["scores"])
                self.log(f"QA [{len(results)}/{len(jobs)}] {iid}_v{k}: "
                         f"{rec['scores']['overall']}/10")
            else:
                self.log(f"QA [{len(results)}/{len(jobs)}] {iid}_v{k}: {rec['error']}")
                if not snapped_exists:
                    p = self._find_pip(pid)
                    if p is not None and p.get("status") != "scored":
                        p["status"] = "queued"
            self.state["qa_done"] = len(snapshot)
            self._update_rate(len(snapshot), len(jobs))
            write_json_atomic(run_dir / "results.json", snapshot)
            self._persist_state()
        self.state["current_item"] = None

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
