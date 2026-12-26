#!/usr/bin/env python3
"""LLAMA CORE // MISSION CONTROL - Monolith (Unraid / Docker) port.

Pure Python 3 stdlib. Serves index.html and /api/telemetry with the same JSON
contract as the Alienware Mission Control, but reads everything from Linux:

  GPU     nvidia-smi (optional; missing nvidia-smi -> gpu.ok = false)
  RAM     /proc/meminfo (host memory, also inside Docker)
  CPU     /proc/stat deltas
  llama   GET {LLAMA_URL}/health, /props, /slots, /metrics
  process llama-server RSS/CPU from /proc when the PID namespace is shared
          (pid: "service:llama-qwen4"); otherwise reported from /health.

Environment:
  LLAMA_URL    default http://127.0.0.1:8080
  PORT         default 8090
  HOST         default 0.0.0.0
  NODE_NAME    default MONOLITH // RTX 3070
  MODEL_LABEL  default Qwen4-35B-A3B
  LLAMA_LOG    optional llama-server log file (docker logs output saved to a file)
  LLAMA_COMPOSE optional compose file to read llama-qwen4 launch flags from
               (default: ./docker-compose.yml next to this file, if present)
  MODELS_DIR   optional dir holding the GGUF files (default /models)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LLAMA_URL = os.environ.get("LLAMA_URL", "http://127.0.0.1:8080").rstrip("/")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8090"))
NODE_NAME = os.environ.get("NODE_NAME", "MONOLITH // RTX 3070")
MODEL_LABEL = os.environ.get("MODEL_LABEL", "Qwen4-35B-A3B")
LLAMA_LOG = os.environ.get("LLAMA_LOG", "")
COMPOSE_PATH = os.environ.get("LLAMA_COMPOSE", os.path.join(BASE_DIR, "docker-compose.yml"))
MODELS_DIR = os.environ.get("MODELS_DIR", "/models")
HISTORY_LEN = 120
POLL = 1.0
TANK_LIMIT = 8000

lock = threading.Lock()
snapshot = {"state": "STARTING", "history": [], "logs": [], "node_name": NODE_NAME}
history = deque(maxlen=HISTORY_LEN)
events = deque(maxlen=60)          # synthesized console lines
START = time.time()


def log_event(msg):
    up = time.time() - START
    mi, s = divmod(up, 60)
    line = "%d.%02d.%03d.000 I monitor: %s" % (int(mi), int(s), int((s % 1) * 1000), msg)
    if not events or not events[-1].endswith(msg):
        events.append(line)


# ---------------------------------------------------------------- helpers
def num(s):
    if s is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", str(s))
    return float(m.group(0)) if m else None


def http_get(path, timeout=1.5):
    try:
        req = urllib.request.Request(LLAMA_URL + path, headers={"Accept": "*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception:
            return e.code, ""
    except Exception:
        return None, ""


def http_json(path, timeout=1.5):
    status, body = http_get(path, timeout)
    if not body.strip():
        return status, None
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


def _gb(b):
    return round(b / (1024.0 ** 3), 2) if b is not None else None


# ---------------------------------------------------------------- GPU
_gpu_state = {"missing": False, "checked": 0.0}
GPU_FIELDS = ("name,utilization.gpu,utilization.memory,memory.used,memory.free,memory.total,"
              "temperature.gpu,power.draw,power.limit,clocks.gr,clocks.mem,fan.speed")


def read_gpu():
    now = time.time()
    if _gpu_state["missing"] and now - _gpu_state["checked"] < 30:
        return {"ok": False, "error": "nvidia-smi not available"}
    exe = shutil.which("nvidia-smi")
    if not exe:
        _gpu_state["missing"], _gpu_state["checked"] = True, now
        return {"ok": False, "error": "nvidia-smi not available"}
    try:
        p = subprocess.run([exe, "--query-gpu=" + GPU_FIELDS, "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5.0, errors="replace")
        out = p.stdout or ""
    except Exception as e:
        return {"ok": False, "error": repr(e)}
    line = next((l for l in out.splitlines() if l.strip()), "")
    if not line or "failed" in line.lower() or "not supported" in line.lower() and "," not in line:
        return {"ok": False, "error": (line or (p.stderr or "").strip())[:200]}
    parts = [x.strip() for x in line.split(",")]
    while len(parts) < 12:
        parts.append("")

    def n(i):
        v = parts[i]
        if not v or v.startswith("[") or "N/A" in v:
            return None
        return num(v)

    return {
        "ok": True, "name": parts[0], "util": n(1), "mem_util": n(2),
        "vram_used": n(3), "vram_free": n(4), "vram_total": n(5), "temp": n(6),
        "power": n(7), "power_limit": n(8), "clock_core": n(9), "clock_mem": n(10), "fan": n(11),
    }


# ---------------------------------------------------------------- system RAM / CPU
_syscpu_prev = {"idle": None, "total": None}
_proc_cpu_prev = {}


def read_system_memory():
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for ln in f:
                k, v = ln.split(":", 1)
                info[k] = float(v.strip().split()[0]) * 1024
        tot, av = info.get("MemTotal"), info.get("MemAvailable")
        if tot:
            st, sf = info.get("SwapTotal"), info.get("SwapFree")
            return {"ram_total_gb": _gb(tot), "ram_used_gb": _gb(tot - av), "ram_avail_gb": _gb(av),
                    "ram_load_pct": int(round((tot - av) / tot * 100)),
                    "commit_total_gb": _gb(st) if st is not None else None,
                    "commit_used_gb": _gb(st - sf) if st is not None and sf is not None else None,
                    "ram_source": "/proc/meminfo"}
    except Exception:
        pass
    return {"ram_total_gb": None, "ram_used_gb": None, "ram_avail_gb": None, "ram_load_pct": None,
            "commit_total_gb": None, "commit_used_gb": None}


def read_system_cpu():
    try:
        with open("/proc/stat") as f:
            vals = [int(x) for x in f.readline().split()[1:]]
        idle_t = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total_t = sum(vals[:8])
    except Exception:
        return None
    prev_i, prev_t = _syscpu_prev["idle"], _syscpu_prev["total"]
    _syscpu_prev["idle"], _syscpu_prev["total"] = idle_t, total_t
    if prev_t is None or total_t <= prev_t:
        return read_system_cpu.last
    pct = (1.0 - (idle_t - prev_i) / float(total_t - prev_t)) * 100.0
    read_system_cpu.last = round(max(0.0, min(100.0, pct)), 1)
    return read_system_cpu.last


read_system_cpu.last = None


def find_llama_pid():
    """Find llama-server in /proc (only works when the PID namespace is shared)."""
    try:
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                with open("/proc/%s/comm" % d) as f:
                    comm = f.read().strip()
            except OSError:
                continue
            if comm.startswith("llama-server") or comm == "llama":
                return int(d)
    except OSError:
        pass
    return None


def read_llama_resources(pid):
    res = {"llama_cpu_pct": None, "llama_rss_gb": None, "llama_private_gb": None, "llama_peak_rss_gb": None}
    if not pid:
        _proc_cpu_prev.clear()
        return res
    try:
        with open("/proc/%d/stat" % pid) as f:
            parts = f.read().rsplit(")", 1)[1].split()
        ticks = float(os.sysconf("SC_CLK_TCK"))
        secs = (int(parts[11]) + int(parts[12])) / ticks
        now = time.perf_counter()
        prev = _proc_cpu_prev.get(pid)
        _proc_cpu_prev.clear()
        _proc_cpu_prev[pid] = (secs, now)
        if prev and now > prev[1] and secs >= prev[0]:
            ncpu = os.cpu_count() or 1
            res["llama_cpu_pct"] = round(max(0.0, min(100.0, (secs - prev[0]) / (now - prev[1]) / ncpu * 100.0)), 1)
        with open("/proc/%d/status" % pid) as f:
            for ln in f:
                if ln.startswith("VmRSS:"):
                    res["llama_rss_gb"] = _gb(float(ln.split()[1]) * 1024)
                elif ln.startswith("VmHWM:"):
                    res["llama_peak_rss_gb"] = _gb(float(ln.split()[1]) * 1024)
                elif ln.startswith("RssAnon:"):
                    res["llama_private_gb"] = _gb(float(ln.split()[1]) * 1024)
    except Exception:
        pass
    return res


# ---------------------------------------------------------------- llama-server API
props_cache = {"data": None, "at": 0.0}


def read_props():
    now = time.time()
    if props_cache["data"] is not None and now - props_cache["at"] < 30:
        return props_cache["data"]
    status, data = http_json("/props", timeout=2.0)
    if status == 200 and isinstance(data, dict):
        dg = data.get("default_generation_settings") or {}
        props_cache["data"] = {
            "model_alias": data.get("model_alias") or MODEL_LABEL,
            "model_ftype": data.get("model_ftype"),
            "model_path": data.get("model_path"),
            "n_ctx": dg.get("n_ctx"),
            "total_slots": data.get("total_slots"),
            "modalities": data.get("modalities"),
            "build_info": data.get("build_info"),
        }
        props_cache["at"] = now
    elif props_cache["data"] is None:
        return None
    return props_cache["data"]


def read_slots():
    status, data = http_json("/slots", timeout=1.5)
    if status != 200 or not isinstance(data, list):
        return None
    slots = []
    for s in data:
        if not isinstance(s, dict):
            continue
        nt = s.get("next_token") or [{}]
        nt0 = nt[0] if isinstance(nt, list) and nt and isinstance(nt[0], dict) else (nt if isinstance(nt, dict) else {})
        n_dec = nt0.get("n_decoded")
        if n_dec is None:
            n_dec = s.get("n_decoded")
        slots.append({
            "id": s.get("id"),
            "is_processing": bool(s.get("is_processing")),
            "id_task": s.get("id_task"),
            "n_ctx": s.get("n_ctx"),
            "n_prompt_tokens": s.get("n_prompt_tokens"),
            "n_prompt_tokens_processed": s.get("n_prompt_tokens_processed"),
            "n_prompt_tokens_cache": s.get("n_prompt_tokens_cache"),
            "n_decoded": n_dec,
            "n_remain": nt0.get("n_remain"),
            "speculative": s.get("speculative"),
        })
    return slots


RE_METRIC = re.compile(r"^([A-Za-z_:][A-Za-z0-9_:]*)(?:\{[^}]*\})?\s+([-+0-9.eEnaN]+)\s*$")


def read_metrics():
    status, body = http_get("/metrics", timeout=1.5)
    if status != 200 or not body:
        return None
    m = {}
    for ln in body.splitlines():
        if not ln or ln.startswith("#"):
            continue
        mm = RE_METRIC.match(ln.strip())
        if not mm:
            continue
        try:
            v = float(mm.group(2))
        except ValueError:
            continue
        key = mm.group(1)
        if key.startswith("llamacpp:"):
            key = key[len("llamacpp:"):]
        m[key] = m.get(key, 0.0) + v if key in m else v
    return m or None


def mget(m, *names):
    if not m:
        return None
    for n in names:
        if n in m:
            return m[n]
    return None


# ---------------------------------------------------------------- rate tracking
class Rates:
    def __init__(self):
        self.prev = None            # (t, predicted_total, prompt_total)
        self.samples = deque(maxlen=30)   # (t, gen_rate, prompt_rate)
        self.task = None            # current task tracking
        self.completed = deque(maxlen=8)
        self.last_prompt_eval = None
        self.last_gen_eval = None
        self.last_draft = None
        self.prev_metrics = None
        self.session = {"turns": 0, "total_tok": 0, "thinking_tok": 0, "tool_tok": 0, "text_tok": 0}
        self.last_turn = None
        self.turns = deque(maxlen=8)
        self.prev_state = None
        self.prev_task_id = None

    def update(self, now, metrics, slot, state, task_id):
        pred = mget(metrics, "tokens_predicted_total")
        ptok = mget(metrics, "prompt_tokens_total")
        gen_rate = prompt_rate = None
        if self.prev is not None:
            pt, ppred, pptok = self.prev
            dt = now - pt
            if dt > 0.2:
                if pred is not None and ppred is not None and pred >= ppred:
                    gen_rate = (pred - ppred) / dt
                if ptok is not None and pptok is not None and ptok >= pptok:
                    prompt_rate = (ptok - pptok) / dt
        if pred is not None or ptok is not None:
            self.prev = (now, pred, ptok)
        self.samples.append((now, gen_rate, prompt_rate))

        # per-task bookkeeping
        active = state in ("GENERATING", "PROMPT_EVAL")
        if active:
            if self.task is None or (task_id is not None and task_id != self.task["task_id"] and task_id >= 0):
                if self.task is not None:
                    self._finish(now)
                self.task = {"task_id": task_id, "t0": now, "pred0": pred, "ptok0": ptok,
                             "max_decoded": 0, "prompt_tokens": None, "gen_rates": [], "pp_rates": []}
            tk = self.task
            if task_id is not None and task_id >= 0:
                tk["task_id"] = task_id
            if slot:
                if slot.get("n_prompt_tokens"):
                    tk["prompt_tokens"] = slot.get("n_prompt_tokens")
                if slot.get("n_decoded"):
                    tk["max_decoded"] = max(tk["max_decoded"], slot["n_decoded"])
            if gen_rate:
                tk["gen_rates"].append(gen_rate)
            if prompt_rate:
                tk["pp_rates"].append(prompt_rate)
        elif self.task is not None:
            self._finish(now, pred, ptok)
        self.prev_metrics = metrics

    def window(self, secs=3.0):
        now = time.time()
        vals = [g for t, g, _ in self.samples if g is not None and now - t <= secs]
        return round(sum(vals) / len(vals), 2) if vals else None

    def _finish(self, now, pred=None, ptok=None):
        tk = self.task
        self.task = None
        if tk is None:
            return
        pm = self.prev_metrics or {}
        pred = pred if pred is not None else mget(pm, "tokens_predicted_total")
        ptok = ptok if ptok is not None else mget(pm, "prompt_tokens_total")
        gen = None
        if pred is not None and tk["pred0"] is not None:
            gen = int(max(0, pred - tk["pred0"]))
        if not gen and tk["max_decoded"]:
            gen = tk["max_decoded"]
        ptokens = tk["prompt_tokens"]
        if ptokens is None and ptok is not None and tk["ptok0"] is not None:
            ptokens = int(max(0, ptok - tk["ptok0"]))
        gen = gen or 0
        ptokens = ptokens or 0
        if gen == 0 and ptokens == 0:
            return
        g_s = mget(pm, "predicted_tokens_seconds")
        p_s = mget(pm, "prompt_tokens_seconds")
        gen_ts = round(g_s, 2) if g_s else (round(sum(tk["gen_rates"]) / len(tk["gen_rates"]), 2) if tk["gen_rates"] else None)
        pp_ts = round(p_s, 2) if p_s else (round(sum(tk["pp_rates"]) / len(tk["pp_rates"]), 2) if tk["pp_rates"] else None)
        rec = {"task_id": tk["task_id"], "prompt_tokens": ptokens, "prompt_tok_s": pp_ts,
               "gen_tokens": gen, "gen_tok_s": gen_ts}
        self.completed.append(rec)
        if ptokens:
            self.last_prompt_eval = {"tokens": ptokens, "tok_s": pp_ts, "ms": None, "ms_per_tok": None}
        if gen:
            self.last_gen_eval = {"tokens": gen, "tok_s": gen_ts, "ms": None, "ms_per_tok": None}
        turn = {"task_id": tk["task_id"], "thinking_tok": ptokens, "tool_tok": 0, "text_tok": gen,
                "total_tok": ptokens + gen, "doubt_hits": 0}
        self.last_turn = turn
        self.turns.append(turn)
        s = self.session
        s["turns"] += 1
        s["thinking_tok"] += ptokens
        s["text_tok"] += gen
        s["total_tok"] += ptokens + gen
        log_event("task %s done: prompt %d tok @ %s t/s, gen %d tok @ %s t/s" % (
            tk["task_id"], ptokens, pp_ts, gen, gen_ts))


rates = Rates()

# ---------------------------------------------------------------- optional log file
RE_PP = re.compile(r"prompt eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens\s*\(\s*([\d.]+)\s*ms per token,\s*([\d.]+)\s*tokens per second")
RE_TG = re.compile(r"(?<!prompt )\beval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens\s*\(\s*([\d.]+)\s*ms per token,\s*([\d.]+)\s*tokens per second")
RE_DRAFT = re.compile(r"draft acceptance\s*=\s*([\d.]+)\s*\(\s*(\d+)\s*accepted\s*/\s*(\d+)\s*generated\),\s*mean len\s*=\s*([\d.]+)")


def read_log_file(path):
    if not path:
        return None
    try:
        st = os.stat(path)
        with open(path, "rb") as f:
            f.seek(max(0, st.st_size - 64 * 1024))
            data = f.read()
    except OSError:
        return {"exists": False}
    lines = data.decode("utf-8", "replace").splitlines()
    res = {"exists": True, "age": round(time.time() - st.st_mtime, 1), "size": st.st_size,
           "lines": lines[-45:], "prompt_eval": None, "gen_eval": None, "draft": None}
    for ln in lines:
        m = RE_PP.search(ln)
        if m and "prompt eval" in ln:
            res["prompt_eval"] = {"ms": float(m.group(1)), "tokens": int(m.group(2)),
                                  "ms_per_tok": float(m.group(3)), "tok_s": float(m.group(4))}
        elif "eval time" in ln and "prompt eval" not in ln:
            m2 = RE_TG.search(ln)
            if m2:
                res["gen_eval"] = {"ms": float(m2.group(1)), "tokens": int(m2.group(2)),
                                   "ms_per_tok": float(m2.group(3)), "tok_s": float(m2.group(4))}
        m = RE_DRAFT.search(ln)
        if m:
            res["draft"] = {"acceptance": float(m.group(1)), "accepted": int(m.group(2)),
                            "generated": int(m.group(3)), "mean_len": float(m.group(4))}
    return res


# ---------------------------------------------------------------- offload / launch flags
DEFAULT_FLAGS = [
    "-m", "/models/Qwen4-35B-A3B/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf",
    "--mmproj", "/models/Qwen4-35B-A3B/mmproj-F16.gguf",
    "-ngl", "99", "--cpu-moe", "--moe-cache-mib", "1800", "--moe-cache-cpu-share", "0.00",
    "--load-mode", "none", "-ot", "per_layer_token_embd=CPU", "-fa", "on", "-c", "32768",
    "-ctk", "q8_0", "-ctv", "q4_0", "-b", "2048", "-ub", "1024", "-np", "1", "-t", "8", "-tb", "12",
    "--spec-type", "draft-mtp", "--spec-draft-n-max", "4",
]


def parse_compose_command(path):
    """Extract the llama-qwen4 command list from a compose file (no YAML lib needed)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    args, in_svc, in_cmd = [], False, False
    svc_indent = None
    for ln in lines:
        if not ln.strip() or ln.strip().startswith("#"):
            continue
        ind = len(ln) - len(ln.lstrip())
        s = ln.strip()
        if re.match(r"^llama-qwen4\s*:", s):
            in_svc, svc_indent, in_cmd = True, ind, False
            continue
        if in_svc and ind <= svc_indent and not s.startswith("-"):
            break
        if not in_svc:
            continue
        if s.startswith("command:"):
            in_cmd = True
            rest = s[len("command:"):].strip()
            if rest.startswith("["):
                args += [a.strip().strip("'\"") for a in rest.strip("[]").split(",")]
                in_cmd = False
            continue
        if in_cmd:
            if s.startswith("- "):
                args.append(s[2:].strip().strip("'\""))
            elif ind <= svc_indent + 2 and not s.startswith("-"):
                in_cmd = False
    return args or None


def flags_to_map(args):
    flags = {}
    i = 0
    while i < len(args):
        t = args[i]
        if re.match(r"^--?[A-Za-z]", t):
            vals = []
            j = i + 1
            limit = 4 if t in ("-ot", "--override-tensor") else 1
            while j < len(args) and len(vals) < limit and not re.match(r"^--?[A-Za-z]", args[j]):
                vals.append(args[j])
                j += 1
            flags.setdefault(t, []).append(vals)
            i = j
        else:
            i += 1
    return flags


def _flag(flags, *names):
    for n in names:
        if n in flags and flags[n]:
            v = flags[n][-1]
            return v[0] if v else None
    return None


def _fint(x):
    return int(x) if x is not None and re.match(r"^-?\d+$", str(x)) else None


def _shard_size(path):
    if not path:
        return None, []
    cands = [path]
    if not os.path.isabs(path):
        cands.append(os.path.join(MODELS_DIR, path))
    # container path /models/... maps to MODELS_DIR
    if path.startswith("/models/"):
        cands.append(os.path.join(MODELS_DIR, path[len("/models/"):]))
    for p in cands:
        d, base = os.path.dirname(p), os.path.basename(p)
        if not os.path.isdir(d):
            continue
        m = re.match(r"^(.*)-\d{5}-of-(\d{5})\.gguf$", base, re.I)
        if m:
            pat = re.compile(r"^" + re.escape(m.group(1)) + r"-\d{5}-of-" + m.group(2) + r"\.gguf$", re.I)
            files = [os.path.join(d, f) for f in sorted(os.listdir(d)) if pat.match(f)]
        else:
            files = [p] if os.path.isfile(p) else []
        if files:
            return sum(os.path.getsize(f) for f in files), [os.path.basename(f) for f in files]
    return None, []


_offload_cache = {"key": None, "data": None}


def parse_offload(metrics=None, logfile=None):
    try:
        sig = os.stat(COMPOSE_PATH).st_mtime
    except OSError:
        sig = None
    key = (sig, bool(metrics and "model_size_bytes" in metrics))
    if _offload_cache["key"] == key and _offload_cache["data"] is not None:
        return _offload_cache["data"]
    args = parse_compose_command(COMPOSE_PATH)
    src = COMPOSE_PATH if args else "built-in Monolith defaults"
    flags = flags_to_map(args or DEFAULT_FLAGS)

    def f1(*names):
        return _flag(flags, *names)

    model_path = f1("-m", "--model")
    mmproj = f1("--mmproj")
    model_bytes, model_files = _shard_size(model_path)
    if not model_bytes and metrics and metrics.get("model_size_bytes"):
        model_bytes = metrics["model_size_bytes"]
    mmproj_bytes = None
    if mmproj:
        for p in (mmproj, os.path.join(MODELS_DIR, mmproj[len("/models/"):]) if mmproj.startswith("/models/") else mmproj):
            try:
                mmproj_bytes = os.path.getsize(p)
                break
            except OSError:
                pass
    cpu_moe = "--cpu-moe" in flags or "-cmoe" in flags
    n_cpu_moe = f1("--n-cpu-moe", "-ncmoe")
    moe_cache = f1("--moe-cache-mib")
    moe_share = f1("--moe-cache-cpu-share")
    overrides = []
    for v in flags.get("-ot", []) + flags.get("--override-tensor", []):
        overrides.extend([x for x in ",".join(v).split(",") if x])
    load_mode = f1("--load-mode") or ("none" if "--no-mmap" in flags else None)
    lazy = f1("--lazy-mode")
    threads, threads_batch = f1("-t", "--threads"), f1("-tb", "--threads-batch")
    ngl = f1("-ngl", "--gpu-layers", "--n-gpu-layers")
    ctk, ctv = f1("-ctk", "--cache-type-k"), f1("-ctv", "--cache-type-v")
    ctx_flag = f1("-c", "--ctx-size")
    spec_type, spec_nmax = f1("--spec-type"), f1("--spec-draft-n-max")

    rules = []
    if ngl:
        rules.append({"tag": "-ngl %s" % ngl, "text": ("all layers assigned to GPU (MoE experts excepted by --cpu-moe)" if cpu_moe
                                                       else "all layers assigned to GPU") if (_fint(ngl) or 0) >= 99 else "%s layers on GPU" % ngl,
                      "where": "gpu"})
    if cpu_moe:
        rules.append({"tag": "--cpu-moe", "text": "MoE expert weights kept in system RAM (CPU)", "where": "cpu"})
    if n_cpu_moe:
        rules.append({"tag": "--n-cpu-moe %s" % n_cpu_moe, "text": "experts of first %s layers on CPU" % n_cpu_moe, "where": "cpu"})
    if moe_cache:
        try:
            mc = "%s MiB" % format(int(float(moe_cache)), ",")
        except ValueError:
            mc = str(moe_cache)
        rules.append({"tag": "--moe-cache-mib %s" % moe_cache, "text": "%s GPU cache for hot MoE experts" % mc, "where": "gpu"})
    if moe_share is not None:
        rules.append({"tag": "--moe-cache-cpu-share %s" % moe_share, "text": "CPU share of MoE cache = %s" % moe_share, "where": "cpu"})
    for ov in overrides:
        rules.append({"tag": "-ot %s" % ov, "text": "tensor override %s" % ov.replace("=", " -> "),
                      "where": "cpu" if ov.upper().endswith("CPU") else "gpu"})
    if load_mode:
        rules.append({"tag": "--load-mode %s" % load_mode,
                      "text": "weights memory-mapped from disk (OS page cache)" if load_mode == "mmap" else "load mode %s (weights read into RAM)" % load_mode,
                      "where": "cpu"})
    if lazy:
        rules.append({"tag": "--lazy-mode %s" % lazy, "text": "lazy tensor loading %s" % lazy, "where": "cpu"})
    if ctk or ctv:
        rules.append({"tag": "KV %s / %s" % (ctk or "f16", ctv or "f16"),
                      "text": "KV cache K=%s V=%s%s" % (ctk or "f16", ctv or "f16", (", ctx %s" % format(int(ctx_flag), ",")) if _fint(ctx_flag) else ""),
                      "where": "gpu"})
    if mmproj:
        rules.append({"tag": "--mmproj", "text": "vision projector (mmproj) on GPU", "where": "gpu"})
    if spec_type:
        rules.append({"tag": spec_type, "text": "MTP speculative decoding, draft n-max %s" % (spec_nmax or "?"), "where": "gpu"})
    if threads:
        rules.append({"tag": "-t %s / -tb %s" % (threads, threads_batch or threads),
                      "text": "%s CPU threads (batch %s)" % (threads, threads_batch or threads), "where": "cpu"})

    params = None
    if metrics and metrics.get("model_n_params"):
        p = metrics["model_n_params"]
        params = "%.2f B" % (p / 1e9) if p >= 1e9 else "%.0f M" % (p / 1e6)
    data = {
        "source_log": logfile if logfile else "llama-server /metrics + /props",
        "source_flags": src,
        "log_verbosity": None,
        "buffers_logged": False,
        "buffers": [], "by_backend": {},
        "gpu_model_mib": None, "cpu_model_mib": None, "gpu_total_mib": None, "cpu_total_mib": None,
        "gpu_model_pct": None, "cpu_model_pct": None,
        "offloaded_layers": None, "n_layers": None,
        "model_path": model_path,
        "model_file_mib": round(model_bytes / 1048576.0, 1) if model_bytes else None,
        "model_files": model_files,
        "mmproj_mib": round(mmproj_bytes / 1048576.0, 1) if mmproj_bytes else None,
        "model_params": params, "model_size_log": None,
        "cpu_moe": cpu_moe, "n_cpu_moe": _fint(n_cpu_moe),
        "moe_cache_mib": float(moe_cache) if moe_cache and re.match(r"^[\d.]+$", moe_cache) else None,
        "moe_cache_cpu_share": moe_share,
        "tensor_overrides": overrides,
        "load_mode": load_mode, "lazy_mode": lazy,
        "mmap_override_warning": False,
        "threads": _fint(threads), "threads_batch": _fint(threads_batch), "log_threads": None,
        "ngl": _fint(ngl),
        "kv_k": ctk, "kv_v": ctv,
        "n_ctx": _fint(ctx_flag),
        "spec_type": spec_type, "spec_draft_n_max": _fint(spec_nmax),
        "batch": _fint(f1("-b", "--batch-size")), "ubatch": _fint(f1("-ub", "--ubatch-size")),
        "flash_attn": f1("-fa", "--flash-attn"),
        "metrics_enabled": "--metrics" in flags,
        "moe_log_lines": [],
        "rules": rules,
        "note": "Per-backend buffer sizes live in the llama-qwen4 container log (docker logs llama-qwen4); placement here is taken from the compose launch flags, model file size and live memory.",
    }
    _offload_cache["key"], _offload_cache["data"] = key, data
    return data


# ---------------------------------------------------------------- collector
_prev = {"state": None, "health": None}


def collect_once():
    t0 = time.time()
    gpu = read_gpu()
    hstatus, hbody = http_json("/health", timeout=1.5)
    health = hbody.get("status") if isinstance(hbody, dict) else None
    online = hstatus == 200
    loading = hstatus == 503
    props = read_props() if (online or loading) else props_cache["data"]
    slots = read_slots() if online else None
    metrics = read_metrics() if online else None
    pid = find_llama_pid()
    try:
        system = read_system_memory()
        system["cpu_pct"] = read_system_cpu()
        system["logical_cores"] = os.cpu_count()
        system.update(read_llama_resources(pid))
        system["llama_pid"] = pid
    except Exception as e:
        system = {"error": repr(e)}
    logfile = read_log_file(LLAMA_LOG)
    try:
        offload = parse_offload(metrics)
    except Exception as e:
        offload = {"error": repr(e)}

    slot = None
    if slots:
        slot = next((s for s in slots if s["is_processing"]), slots[0])
    busy = mget(metrics, "requests_processing")

    state, detail = "IDLE", "waiting for request"
    if not online and not loading and pid is None:
        state, detail = "OFFLINE", "llama-server not reachable at %s" % LLAMA_URL
    elif loading or (not online and pid is not None):
        state, detail = "STARTING", "loading model / HTTP not ready"
    else:
        if slot is not None:
            if slot["is_processing"]:
                nd = slot.get("n_decoded") or 0
                state = "GENERATING" if nd > 0 else "PROMPT_EVAL"
        elif busy:
            state = "GENERATING"
        if state == "GENERATING":
            detail = "decoding tokens"
        elif state == "PROMPT_EVAL":
            detail = "processing prompt"

    task_id = slot.get("id_task") if slot else None
    if task_id is not None and task_id < 0:
        task_id = None
    rates.update(t0, metrics, slot, state, task_id)

    n_decoded = slot.get("n_decoded") if slot else None
    n_gen = n_decoded
    if state == "GENERATING" and not n_gen and rates.task is not None:
        pred = mget(metrics, "tokens_predicted_total")
        if pred is not None and rates.task["pred0"] is not None:
            n_gen = int(max(0, pred - rates.task["pred0"]))
    if state == "PROMPT_EVAL":
        n_gen = n_decoded or 0

    ctx_used = None
    prompt_progress = None
    if slot is not None:
        npt = slot.get("n_prompt_tokens")
        if npt:
            ctx_used = npt + (n_decoded or 0) if state != "IDLE" or npt else npt
        if state == "PROMPT_EVAL" and npt:
            prompt_progress = {"total": npt, "processed": slot.get("n_prompt_tokens_processed"),
                               "cached": slot.get("n_prompt_tokens_cache")}
    kv_ratio = mget(metrics, "kv_cache_usage_ratio")
    n_ctx = (props or {}).get("n_ctx") or (slot or {}).get("n_ctx")
    if ctx_used is None and kv_ratio is not None and n_ctx:
        ctx_used = int(round(kv_ratio * n_ctx))
    kv_pct = None
    if kv_ratio is not None:
        kv_pct = round(kv_ratio * 100, 1)
    elif ctx_used is not None and n_ctx:
        kv_pct = round(ctx_used / n_ctx * 100, 1)

    live_gen = rates.window(3.0)
    tg_last = mget(metrics, "predicted_tokens_seconds")
    tg = None
    if state == "GENERATING" and live_gen:
        tg = live_gen
    elif rates.last_gen_eval and rates.last_gen_eval.get("tok_s"):
        tg = rates.last_gen_eval["tok_s"]
    elif tg_last:
        tg = round(tg_last, 2)
    tg3 = live_gen if state == "GENERATING" else None
    live_tok = (tg3 if tg3 is not None else (tg or 0.0)) if state == "GENERATING" else 0.0

    prompt_eval = rates.last_prompt_eval
    gen_eval = rates.last_gen_eval
    draft = None
    d_tot = mget(metrics, "spec_decode_num_draft_tokens_total", "draft_tokens_total")
    d_acc = mget(metrics, "spec_decode_num_accepted_tokens_total", "draft_tokens_accepted_total")
    d_steps = mget(metrics, "draft_verify_steps_total", "spec_decode_num_drafts_total")
    if d_tot:
        acc = (d_acc or 0) / d_tot
        mean_len = (1 + (d_acc or 0) / d_steps) if d_steps else 1 + acc * 4
        draft = {"acceptance": round(acc, 4), "accepted": int(d_acc or 0), "generated": int(d_tot),
                 "mean_len": round(mean_len, 2)}
    elif mget(metrics, "draft_acceptance_rate") is not None:
        draft = {"acceptance": metrics["draft_acceptance_rate"], "accepted": None, "generated": None,
                 "mean_len": mget(metrics, "draft_mean_accept_len") or 1}
    if logfile and logfile.get("exists"):
        prompt_eval = logfile.get("prompt_eval") or prompt_eval
        gen_eval = logfile.get("gen_eval") or gen_eval
        draft = logfile.get("draft") or draft

    if _prev["state"] != state:
        log_event("state %s -> %s%s" % (_prev["state"] or "START", state, (" (task %s)" % task_id) if task_id is not None else ""))
        _prev["state"] = state
    if metrics is None and online and _prev.get("metrics_warned") is None:
        log_event("/metrics unavailable - start llama-qwen4 with --metrics for tok/s counters")
        _prev["metrics_warned"] = True

    proc_running = pid is not None or online or loading
    process = {"running": proc_running, "pid": pid,
               "ram_gb": system.get("llama_rss_gb") if isinstance(system, dict) else None,
               "count": 1 if proc_running else 0,
               "source": "/proc" if pid is not None else ("/health" if proc_running else None)}

    logs = (logfile.get("lines") if logfile and logfile.get("exists") else None) or list(events)
    snap = {
        "ts": t0,
        "node_name": NODE_NAME,
        "model_label": MODEL_LABEL,
        "state": state,
        "detail": detail,
        "gpu": gpu,
        "process": process,
        "llama": {
            "online": online,
            "health_status": hstatus,
            "health": health,
            "props": props,
            "slots": slots,
            "metrics_available": metrics is not None,
            "metrics": {k: metrics[k] for k in sorted(metrics)} if metrics else None,
            "task_id": task_id,
            "n_gen": n_gen,
            "n_decoded": n_decoded,
            "tg": tg,
            "tg_3s": tg3,
            "live_tok_s": round(live_tok or 0.0, 2),
            "prompt_tok_s_live": None,
            "ctx_used": ctx_used,
            "kv_cache_pct": kv_pct,
            "requests_processing": busy,
            "requests_deferred": mget(metrics, "requests_deferred"),
            "tokens_predicted_total": mget(metrics, "tokens_predicted_total"),
            "prompt_tokens_total": mget(metrics, "prompt_tokens_total"),
            "prompt_progress": prompt_progress,
            "prompt_eval": prompt_eval,
            "gen_eval": gen_eval,
            "draft": draft,
            "recent_tasks": list(rates.completed)[-6:],
            "log_age_s": logfile.get("age") if logfile and logfile.get("exists") else None,
            "log_exists": bool(logfile and logfile.get("exists")) or True,
            "log_size": logfile.get("size") if logfile and logfile.get("exists") else None,
            "phase_from_log": state if state in ("GENERATING", "PROMPT_EVAL", "IDLE") else None,
        },
        "logs": logs,
        "system": system,
        "offload": offload,
        "turn_tokens": {
            "live_active": state in ("GENERATING", "PROMPT_EVAL"),
            "live_n_gen": int((n_gen or 0) + ((slot or {}).get("n_prompt_tokens") or 0)) if state in ("GENERATING", "PROMPT_EVAL") else 0,
            "live_task_id": task_id,
            "watchdog_limit": TANK_LIMIT,
            "last_turn": rates.last_turn,
            "recent_turns": list(rates.turns),
            "session_totals": dict(rates.session),
            "cline_file": None,
            "usage_available": True,
        },
        "ntfy": {"enabled": False, "mode": "disabled"},
        "webhook": {"enabled": False},
    }
    history.append({
        "ts": round(t0, 1),
        "tok_s": round(live_tok or 0.0, 2),
        "gpu_util": gpu.get("util"),
        "vram_used": gpu.get("vram_used"),
        "temp": gpu.get("temp"),
        "power": gpu.get("power"),
        "state": state,
        "cpu_util": system.get("cpu_pct") if isinstance(system, dict) else None,
        "llama_cpu": system.get("llama_cpu_pct") if isinstance(system, dict) else None,
        "ram_used_gb": system.get("ram_used_gb") if isinstance(system, dict) else None,
    })
    snap["history"] = list(history)
    snap["collect_ms"] = round((time.time() - t0) * 1000, 1)
    return snap


def collector():
    global snapshot
    read_system_cpu()
    while True:
        try:
            snap = collect_once()
        except Exception as e:
            import traceback
            traceback.print_exc()
            snap = dict(snapshot)
            snap["collector_error"] = repr(e)
        with lock:
            snapshot = snap
        time.sleep(POLL)


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "LlamaMonitorMonolith/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("MONITOR_ACCESS_LOG"):
            sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(BASE_DIR, "index.html"), "rb") as f:
                    self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                self._send(500, b"index.html missing", "text/plain")
        elif path in ("/api/telemetry", "/api/status"):
            with lock:
                data = snapshot
            self._send(200, json.dumps(data, default=str).encode("utf-8"), "application/json")
        elif path == "/healthz":
            self._send(200, b'{"status":"ok"}', "application/json")
        else:
            self._send(404, b"not found", "text/plain")


def main():
    log_event("monitor started for %s (%s), llama at %s" % (NODE_NAME, MODEL_LABEL, LLAMA_URL))
    threading.Thread(target=collector, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("Mission Control (%s) serving http://%s:%d  llama=%s" % (NODE_NAME, HOST, PORT, LLAMA_URL), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
