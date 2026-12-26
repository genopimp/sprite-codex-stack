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
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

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

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0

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


def write_json_atomic(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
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
        write_json_atomic(run_dir / "state.json", snap)

    def set_stage(self, stage: str, **extra) -> None:
        self.state["stage"] = stage
        self.state.update(extra)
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

    # -- public API ----------------------------------------------------------
    def start(self, source: str, variants: int = 2, size=(64, 64),
              rewrite: bool = True) -> str:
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
                "created": datetime.now().isoformat(timespec="seconds"),
                "render_done": 0, "render_total": 0,
                "qa_done": 0, "qa_total": 0,
                "error": None,
            }
            self.log(f"run {rid} started from {source}")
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
                # ALWAYS restart llama-server, even on failure/cancel, and
                # wait for /health before QA. If it was not running before,
                # still start it.
                self._restart_llama_stage()
            if self.cancel_requested:
                self._finish_cancelled()
                return
            if not bake_ok:
                self.state["stage"] = "failed"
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
            self.state["error"] = str(exc)
            self.log(f"run FAILED: {exc}")
            self.log(traceback.format_exc(limit=4))
            try:
                if self.stopped_llama and not llama_pids():
                    start_llama()
            except Exception:  # noqa: BLE001
                pass
            self._persist_state()

    def _finish_cancelled(self) -> None:
        self.state["stage"] = "cancelled"
        self.log("run cancelled (llama-server restored)" if not llama_pids()
                 else "run cancelled")
        self._persist_state()
    def _prepare(self, source: str, run_dir: Path) -> list:
        self.set_stage("preparing_prompts")
        raw = desc_parser.parse_file(source)
        if not raw:
            raise ValueError(f"no sprite descriptions found in {source}")
        entries = desc_parser.normalize_all(raw)
        self.log(f"parsed {len(entries)} descriptions from {source}")

        if self.state.get("rewrite") and prompts.llama_is_up():
            self.log("rewriting prompts with local Qwen (llama-server up)")
            for e in entries:
                if self.cancel_requested:
                    break
                rewritten = prompts.rewrite_prompt(e["sdxl_prompt"])
                if rewritten:
                    rewritten = clip_trim.strip_style_boilerplate(rewritten)
                if rewritten:
                    e["sdxl_prompt"] = rewritten
                    self.log(f"  {e['id']}: rewritten")
                else:
                    self.log(f"  {e['id']}: rewrite failed, keeping source text")
        elif self.state.get("rewrite"):
            self.log("llama-server not up; skipping Qwen rewrite")

        for e in entries:
            e["sdxl_prompt"] = clip_trim.trim_prompt(e["sdxl_prompt"])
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
            self.log(line)
            self._persist_state()
        rc = self.proc.wait()
        self.proc = None
        if rc != 0 and not self.cancel_requested:
            self.log(f"baker exited with code {rc}")
            return False
        self.log(f"baker finished (exit {rc})")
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
        self.log(f"QA: {len(jobs)} sprites")
        for n, (e, k) in enumerate(jobs, 1):
            if self.cancel_requested:
                return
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
            }
            if not snapped.exists():
                rec["error"] = "snapped PNG missing (render skipped or failed)"
                self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k}: {rec['error']}")
            else:
                try:
                    img = qa.prepare_qa_image(snapped)
                    uri = qa.image_to_data_uri(img)
                    text = qa.ask_qwen_score(rec["description"], uri)
                    rec["scores"] = qa.parse_scores(text)
                    self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k} "
                             f"overall={rec['scores']['overall']} "
                             f"pass={rec['scores']['pass_flag']}")
                except Exception as exc:  # noqa: BLE001 - per-sprite isolation
                    rec["error"] = f"QA failed: {exc}"
                    self.log(f"[{n}/{len(jobs)}] {cat}/{iid}_v{k}: {rec['error']}")
            results.append(rec)
            self.state["qa_done"] = n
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
        print("usage: python runner.py <source-file> [variants] [--no-rewrite]")
        sys.exit(1)
    src = sys.argv[1]
    var = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 2
    rw = "--no-rewrite" not in sys.argv
    rid = MANAGER.start(src, variants=var, rewrite=rw)
    print(f"started run {rid}")
    while MANAGER.busy():
        time.sleep(1.0)
    print(json.dumps(MANAGER.snapshot(), indent=2))