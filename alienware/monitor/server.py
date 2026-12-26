#!/usr/bin/env python3
"""Alienware llama-server + GPU mission-control monitor. Python 3 stdlib only."""
import csv
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.environ.get("LLAMA_LOG", r"D:\LLM\llama-server.log")
LLAMA_URL = os.environ.get("LLAMA_URL", "http://127.0.0.1:8080")
HOST = "127.0.0.1"
PORT_CANDIDATES = [int(os.environ.get("MONITOR_PORT", "8090")), 8091, 8092, 8093]
IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0
TAIL_BYTES = 64 * 1024
HISTORY_LEN = 120
POLL = 1.0

lock = threading.Lock()
snapshot = {"state": "STARTING", "history": [], "logs": []}

# ---------------------------------------------------------------- helpers
def run_cmd(args, timeout=4.0):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           creationflags=CREATE_NO_WINDOW, errors="replace")
        return p.stdout or ""
    except Exception:
        return ""

def http_json(path, timeout=1.5):
    try:
        req = urllib.request.Request(LLAMA_URL + path, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, json.loads(body) if body.strip() else None
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return e.code, None
    except Exception:
        return None, None

def num(s):
    if s is None:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", str(s))
    return float(m.group(0)) if m else None

# ---------------------------------------------------------------- GPU
def read_gpu():
    out = run_cmd(["nvidia-smi",
                   "--query-gpu=name,utilization.gpu,utilization.memory,memory.used,memory.free,memory.total,"
                   "temperature.gpu,power.draw,power.limit,clocks.gr,clocks.mem,fan.speed",
                   "--format=csv,noheader"], timeout=5.0)
    line = next((l for l in out.splitlines() if l.strip()), "")
    if not line:
        return {"ok": False}
    parts = [p.strip() for p in line.split(",")]
    while len(parts) < 12:
        parts.append("")
    g = {
        "ok": True,
        "name": parts[0],
        "util": num(parts[1]),
        "mem_util": num(parts[2]),
        "vram_used": num(parts[3]),
        "vram_free": num(parts[4]),
        "vram_total": num(parts[5]),
        "temp": num(parts[6]),
        "power": num(parts[7]),
        "power_limit": num(parts[8]),
        "clock_core": num(parts[9]),
        "clock_mem": num(parts[10]),
        "fan": num(parts[11]),
    }
    return g

# ---------------------------------------------------------------- process
def read_process():
    if not IS_WIN:
        return {"running": False}
    out = run_cmd(["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"])
    procs = []
    try:
        for row in csv.reader(io.StringIO(out)):
            if len(row) >= 5 and row[0].lower() == "llama-server.exe":
                mem_kb = num(row[4].replace(",", "").replace("\u00a0", "")) or 0
                procs.append({"pid": int(row[1]), "ram_gb": round(mem_kb / 1024 / 1024, 2)})
    except Exception:
        pass
    if not procs:
        return {"running": False, "pid": None, "ram_gb": None, "count": 0}
    procs.sort(key=lambda p: -(p["ram_gb"] or 0))
    return {"running": True, "pid": procs[0]["pid"], "ram_gb": procs[0]["ram_gb"], "count": len(procs)}

# ---------------------------------------------------------------- log parsing
RE_TS = re.compile(r"^(\d+)\.(\d+)\.(\d+)\.(\d+)\s+([IWED])\s")
RE_NGEN = re.compile(r"n_gen\s*=\s*(\d+),\s*tg\s*=\s*([\d.]+)\s*t/s,\s*tg_3s\s*=\s*([\d.]+)\s*t/s")
RE_TASK = re.compile(r"task\s+(-?\d+)")
RE_LAUNCH = re.compile(r"launch_slot_")
RE_RELEASE = re.compile(r"slot\s+release:|stop processing")
RE_PP = re.compile(r"prompt eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens\s*\(\s*([\d.]+)\s*ms per token,\s*([\d.]+)\s*tokens per second")
RE_TG = re.compile(r"(?<!prompt )\beval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens\s*\(\s*([\d.]+)\s*ms per token,\s*([\d.]+)\s*tokens per second")
RE_TOTAL = re.compile(r"total time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens")
RE_DRAFT = re.compile(r"draft acceptance\s*=\s*([\d.]+)\s*\(\s*(\d+)\s*accepted\s*/\s*(\d+)\s*generated\),\s*mean len\s*=\s*([\d.]+)")
RE_PP_PROG = re.compile(r"prompt processing progress|progress\s*=\s*[\d.]+")

def ts_seconds(line):
    m = RE_TS.match(line)
    if not m:
        return None
    mi, s, ms, us = (int(x) for x in m.groups()[:4])
    return mi * 60 + s + ms / 1000.0 + us / 1e6

def read_tail(path, nbytes=TAIL_BYTES):
    try:
        st = os.stat(path)
    except OSError:
        return None, [], None
    try:
        with open(path, "rb") as f:
            size = st.st_size
            start = max(0, size - nbytes)
            f.seek(start)
            data = f.read()
    except OSError:
        return st, [], st.st_mtime
    text = data.decode("utf-8", "replace")
    lines = text.splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    return st, lines, st.st_mtime

def parse_log(path, proc_running):
    st, lines, mtime = read_tail(path)
    res = {
        "log_exists": st is not None,
        "log_age_s": round(time.time() - mtime, 1) if mtime else None,
        "log_size": st.st_size if st else None,
        "lines": lines[-45:],
        "task_id": None, "n_gen": None, "tg": None, "tg_3s": None,
        "last_event": None, "phase_from_log": None,
        "prompt_eval": None, "gen_eval": None, "draft": None,
        "tasks_completed": 0,
        "recent_tasks": [],
    }
    if not lines:
        return res
    last_launch = last_release = last_ngen = last_pp_done = -1
    launch_task = None
    tasks = []
    cur_task = {}
    for i, ln in enumerate(lines):
        if RE_LAUNCH.search(ln):
            last_launch = i
            m = RE_TASK.search(ln)
            launch_task = int(m.group(1)) if m else None
        if RE_RELEASE.search(ln):
            last_release = i
        m = RE_NGEN.search(ln)
        if m:
            last_ngen = i
            res["n_gen"] = int(m.group(1))
            res["tg"] = float(m.group(2))
            res["tg_3s"] = float(m.group(3))
            mt = RE_TASK.search(ln)
            if mt:
                res["task_id"] = int(mt.group(1))
        m = RE_PP.search(ln)
        if m and "prompt eval" in ln:
            last_pp_done = i
            res["prompt_eval"] = {"ms": float(m.group(1)), "tokens": int(m.group(2)),
                                  "ms_per_tok": float(m.group(3)), "tok_s": float(m.group(4))}
            mt = RE_TASK.search(ln)
            cur_task = {"task_id": int(mt.group(1)) if mt else None, "prompt_tokens": int(m.group(2)),
                        "prompt_tok_s": float(m.group(4))}
        elif "eval time" in ln and "prompt eval" not in ln:
            m2 = RE_TG.search(ln)
            if m2:
                res["gen_eval"] = {"ms": float(m2.group(1)), "tokens": int(m2.group(2)),
                                   "ms_per_tok": float(m2.group(3)), "tok_s": float(m2.group(4))}
                cur_task["gen_tokens"] = int(m2.group(2))
                cur_task["gen_tok_s"] = float(m2.group(4))
        m = RE_DRAFT.search(ln)
        if m:
            res["draft"] = {"acceptance": float(m.group(1)), "accepted": int(m.group(2)),
                            "generated": int(m.group(3)), "mean_len": float(m.group(4))}
        if RE_RELEASE.search(ln) and cur_task:
            mt = RE_TASK.search(ln)
            if mt and cur_task.get("task_id") is None:
                cur_task["task_id"] = int(mt.group(1))
            tasks.append(cur_task)
            cur_task = {}
    res["tasks_completed"] = len(tasks)
    res["recent_tasks"] = tasks[-6:]

    last = len(lines) - 1
    if last_release > last_launch:
        res["phase_from_log"] = "IDLE"
        res["last_event"] = "release"
    elif last_launch >= 0:
        res["task_id"] = launch_task if launch_task is not None else res["task_id"]
        if last_ngen > last_launch:
            res["phase_from_log"] = "GENERATING"
            res["last_event"] = "n_gen"
        else:
            res["phase_from_log"] = "PROMPT_EVAL"
            res["last_event"] = "launch"
        if last_ngen <= last_launch:
            res["n_gen"] = 0
            res["tg"] = None
            res["tg_3s"] = None
    else:
        # no launch in tail window
        if last_ngen >= 0 and last_ngen > last_release:
            res["phase_from_log"] = "GENERATING"
        elif last_release >= 0:
            res["phase_from_log"] = "IDLE"
    # time since last n_gen line, in log-uptime seconds, compared with the newest log line
    if last_ngen >= 0:
        t_last = ts_seconds(lines[last])
        t_ng = ts_seconds(lines[last_ngen])
        if t_last is not None and t_ng is not None:
            res["since_last_ngen_log_s"] = round(t_last - t_ng, 2)
    return res

# ---------------------------------------------------------------- collector
props_cache = {"data": None, "at": 0.0}
history = deque(maxlen=HISTORY_LEN)

def read_props():
    now = time.time()
    if props_cache["data"] is not None and now - props_cache["at"] < 30:
        return props_cache["data"]
    status, data = http_json("/props", timeout=2.0)
    if status == 200 and isinstance(data, dict):
        dg = data.get("default_generation_settings") or {}
        props_cache["data"] = {
            "model_alias": data.get("model_alias"),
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
        nt = (s.get("next_token") or [{}])
        nt0 = nt[0] if nt else {}
        slots.append({
            "id": s.get("id"),
            "is_processing": bool(s.get("is_processing")),
            "id_task": s.get("id_task"),
            "n_ctx": s.get("n_ctx"),
            "n_prompt_tokens": s.get("n_prompt_tokens"),
            "n_prompt_tokens_processed": s.get("n_prompt_tokens_processed"),
            "n_prompt_tokens_cache": s.get("n_prompt_tokens_cache"),
            "n_decoded": nt0.get("n_decoded"),
            "n_remain": nt0.get("n_remain"),
            "speculative": s.get("speculative"),
        })
    return slots

# ---------------------------------------------------------------- system RAM / CPU (Windows ctypes, no subprocesses)
SYS_PATH = os.environ.get("LLAMA_START_SCRIPT", r"D:\LLM\start-qwen4.ps1")
HEAD_BYTES = 128 * 1024

_syscpu_prev = {"idle": None, "total": None}
_proc_cpu_prev = {}   # pid -> (proc_time_seconds, wall)
_proc_handle = {"pid": None, "h": None}

if IS_WIN:
    import ctypes
    from ctypes import wintypes

    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong)]

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class _PMC_EX(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t)]

    try:
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.OpenProcess.restype = wintypes.HANDLE
        _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        _k32.CloseHandle.argtypes = [wintypes.HANDLE]
        _k32.GetSystemTimes.argtypes = [ctypes.POINTER(_FILETIME)] * 3
        _k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
        _k32.GlobalMemoryStatusEx.restype = wintypes.BOOL
        _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(_FILETIME)] * 4
        try:
            _gpm = _k32.K32GetProcessMemoryInfo
        except AttributeError:
            _gpm = ctypes.WinDLL("psapi").GetProcessMemoryInfo
        _gpm.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC_EX), wintypes.DWORD]
    except Exception:
        _k32 = None
        _gpm = None
else:
    _k32 = None
    _gpm = None

def _ft(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

def _gb(b):
    return round(b / (1024.0 ** 3), 2) if b is not None else None

def _psapi_memory():
    """Fallback: psapi GetPerformanceInfo (physical pages)."""
    try:
        class _PERF(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                        ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t), ("PhysicalAvailable", ctypes.c_size_t),
                        ("SystemCache", ctypes.c_size_t), ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                        ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t), ("HandleCount", wintypes.DWORD),
                        ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]
        try:
            fn = _k32.K32GetPerformanceInfo
        except AttributeError:
            fn = ctypes.WinDLL("psapi").GetPerformanceInfo
        p = _PERF()
        p.cb = ctypes.sizeof(_PERF)
        if not fn(ctypes.byref(p), p.cb):
            return None
        tot = p.PhysicalTotal * p.PageSize
        av = p.PhysicalAvailable * p.PageSize
        if not tot:
            return None
        return {"ram_total_gb": _gb(tot), "ram_used_gb": _gb(tot - av), "ram_avail_gb": _gb(av),
                "ram_load_pct": int(round((tot - av) / tot * 100)),
                "commit_total_gb": _gb(p.CommitLimit * p.PageSize), "commit_used_gb": _gb(p.CommitTotal * p.PageSize),
                "ram_source": "GetPerformanceInfo"}
    except Exception as e:
        _psapi_memory.err = repr(e)
        return None

def read_system_memory():
    if _k32 is not None:
        m = _MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        ok = _k32.GlobalMemoryStatusEx(ctypes.byref(m))
        if not ok:
            read_system_memory.last_error = ctypes.get_last_error()
        if ok:
            used = m.ullTotalPhys - m.ullAvailPhys
            return {
                "ram_total_gb": _gb(m.ullTotalPhys), "ram_used_gb": _gb(used),
                "ram_avail_gb": _gb(m.ullAvailPhys), "ram_load_pct": int(m.dwMemoryLoad),
                "commit_total_gb": _gb(m.ullTotalPageFile),
                "commit_used_gb": _gb(m.ullTotalPageFile - m.ullAvailPageFile),
            }
    if _k32 is not None:
        s = _psapi_memory()
        if s:
            return s
    try:  # Linux fallback (box testing)
        info = {}
        with open("/proc/meminfo") as f:
            for ln in f:
                k, v = ln.split(":", 1)
                info[k] = float(v.strip().split()[0]) * 1024
        tot, av = info.get("MemTotal"), info.get("MemAvailable")
        if tot:
            return {"ram_total_gb": _gb(tot), "ram_used_gb": _gb(tot - av), "ram_avail_gb": _gb(av),
                    "ram_load_pct": int(round((tot - av) / tot * 100)), "commit_total_gb": None, "commit_used_gb": None}
    except Exception:
        pass
    return {"ram_total_gb": None, "ram_used_gb": None, "ram_avail_gb": None, "ram_load_pct": None,
            "commit_total_gb": None, "commit_used_gb": None}

def read_system_cpu():
    if _k32 is not None:
        idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
        if not _k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
            return None
        idle_t, total_t = _ft(idle), _ft(kern) + _ft(user)  # kernel time includes idle
    else:
        try:
            with open("/proc/stat") as f:
                vals = [int(x) for x in f.readline().split()[1:]]
            idle_t, total_t = vals[3] + (vals[4] if len(vals) > 4 else 0), sum(vals)
        except Exception:
            return None
    prev_i, prev_t = _syscpu_prev["idle"], _syscpu_prev["total"]
    _syscpu_prev["idle"], _syscpu_prev["total"] = idle_t, total_t
    if prev_t is None or total_t <= prev_t:
        return None
    pct = (1.0 - (idle_t - prev_i) / float(total_t - prev_t)) * 100.0
    return round(max(0.0, min(100.0, pct)), 1)

def _open_proc(pid):
    if _proc_handle["pid"] == pid and _proc_handle["h"]:
        return _proc_handle["h"]
    if _proc_handle["h"]:
        try:
            _k32.CloseHandle(_proc_handle["h"])
        except Exception:
            pass
    h = _k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    _proc_handle["pid"], _proc_handle["h"] = pid, (h or None)
    return _proc_handle["h"]

def _llama_cpu_pct(pid, proc_seconds):
    now = time.perf_counter()
    ncpu = os.cpu_count() or 1
    prev = _proc_cpu_prev.get(pid)
    _proc_cpu_prev.clear()
    _proc_cpu_prev[pid] = (proc_seconds, now)
    if not prev or now <= prev[1] or proc_seconds < prev[0]:
        return None
    pct = (proc_seconds - prev[0]) / (now - prev[1]) / ncpu * 100.0
    return round(max(0.0, min(100.0, pct)), 1)

def read_llama_resources(pid):
    res = {"llama_cpu_pct": None, "llama_rss_gb": None, "llama_private_gb": None, "llama_peak_rss_gb": None}
    if not pid:
        _proc_cpu_prev.clear()
        return res
    if _k32 is not None:
        h = _open_proc(pid)
        if not h:
            return res
        c, e, k, u = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
        if _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            res["llama_cpu_pct"] = _llama_cpu_pct(pid, (_ft(k) + _ft(u)) / 1e7)
        pmc = _PMC_EX()
        pmc.cb = ctypes.sizeof(_PMC_EX)
        if _gpm and _gpm(h, ctypes.byref(pmc), pmc.cb):
            res["llama_rss_gb"] = _gb(pmc.WorkingSetSize)
            res["llama_private_gb"] = _gb(pmc.PrivateUsage)
            res["llama_peak_rss_gb"] = _gb(pmc.PeakWorkingSetSize)
        return res
    try:  # Linux fallback (box testing)
        with open("/proc/%d/stat" % pid) as f:
            parts = f.read().rsplit(")", 1)[1].split()
        ticks = float(os.sysconf("SC_CLK_TCK"))
        res["llama_cpu_pct"] = _llama_cpu_pct(pid, (int(parts[11]) + int(parts[12])) / ticks)
        with open("/proc/%d/status" % pid) as f:
            for ln in f:
                if ln.startswith("VmRSS:"):
                    res["llama_rss_gb"] = _gb(float(ln.split()[1]) * 1024)
    except Exception:
        pass
    return res

def read_system(pid):
    s = read_system_memory()
    s["cpu_pct"] = read_system_cpu()
    s["logical_cores"] = os.cpu_count()
    s.update(read_llama_resources(pid))
    s["llama_pid"] = pid
    return s

# ---------------------------------------------------------------- startup offload breakdown (cached)
_offload_cache = {"key": None, "data": None}

def _sig(path):
    try:
        st = os.stat(path)
        return (st.st_mtime, st.st_size, getattr(st, "st_ino", 0))
    except OSError:
        return None

def _read_head(path, nbytes=HEAD_BYTES):
    try:
        with open(path, "rb") as f:
            return f.read(nbytes).decode("utf-8", "replace")
    except OSError:
        return ""

def parse_launch_flags(text):
    """Flags from start-qwen4.ps1 ('-m', $model, '--cpu-moe', ...) -> {flag: [[values], ...]}."""
    flat = []
    for a, b, c in re.findall(r"'([^']*)'|\"([^\"]*)\"|(\$[A-Za-z_]\w*|[^\s,]+)", text):
        flat.append(a if a else (b if b else c))
    var_vals = {}
    for m in re.finditer(r"^\s*(\$[A-Za-z_]\w*)\s*=\s*'([^']*)'", text, re.M):
        var_vals[m.group(1)] = m.group(2)
    flat = [var_vals.get(t, t) for t in flat]
    is_flag = lambda t: t.startswith("-") and not re.match(r"^-\d", t) and t not in ("-",)
    flags = {}
    i = 0
    while i < len(flat):
        t = flat[i]
        if is_flag(t) and t.startswith("-") and re.match(r"^--?[A-Za-z]", t):
            vals = []
            j = i + 1
            limit = 4 if t in ("-ot", "--override-tensor") else 1
            while j < len(flat) and len(vals) < limit and not re.match(r"^--?[A-Za-z]", flat[j]) and not flat[j].startswith("$"):
                vals.append(flat[j])
                j += 1
            flags.setdefault(t, []).append(vals)
            i = j
        else:
            i += 1
    return flags

def _flag(flags, *names):
    for n in names:
        if n in flags and flags[n]:
            return flags[n][-1]
    return None

def _model_files_size(model_path):
    if not model_path:
        return None, []
    try:
        d = os.path.dirname(model_path)
        base = os.path.basename(model_path)
        m = re.match(r"^(.*)-\d{5}-of-(\d{5})\.gguf$", base, re.I)
        files = []
        if m and os.path.isdir(d):
            pat = re.compile(r"^" + re.escape(m.group(1)) + r"-\d{5}-of-" + m.group(2) + r"\.gguf$", re.I)
            files = [os.path.join(d, f) for f in sorted(os.listdir(d)) if pat.match(f)]
        elif os.path.isfile(model_path):
            files = [model_path]
        total = sum(os.path.getsize(f) for f in files)
        return (total if files else None), [os.path.basename(f) for f in files]
    except OSError:
        return None, []

RE_BUF = re.compile(r"([A-Za-z][A-Za-z0-9_\-]*)\s+(model|KV|compute|output|KV_unified)?\s*buffer size\s*=\s*([\d.]+)\s*MiB", re.I)

def parse_offload(log_path=LOG_PATH, start_path=SYS_PATH):
    key = (_sig(log_path), _sig(start_path))
    if _offload_cache["key"] == key and _offload_cache["data"] is not None:
        return _offload_cache["data"]
    lines = _read_head(log_path).splitlines()
    cut = len(lines)
    for i, ln in enumerate(lines):
        if "listening on http" in ln or "server is listening" in ln or "load_model: model loaded" in ln or "srv  server_run_i: model loaded" in ln:
            cut = min(len(lines), i + 3)
            break
    startup = lines[:cut]

    buffers = []
    offloaded = n_layers = log_threads = verbosity = n_ctx = None
    kv_k = kv_v = model_params = model_size_log = None
    mmap_override_warn = False
    moe_lines, overrides_log = [], []
    for ln in startup:
        if "buffer size" in ln:
            m = RE_BUF.search(ln)
            if m:
                buffers.append({"backend": m.group(1), "kind": (m.group(2) or "other"), "mib": float(m.group(3))})
        m = re.search(r"offloaded\s+(\d+)\s*/\s*(\d+)\s+layers to GPU", ln)
        if m:
            offloaded, n_layers = int(m.group(1)), int(m.group(2))
        m = re.search(r"\bn_layer\s*=\s*(\d+)", ln)
        if m and n_layers is None:
            n_layers = int(m.group(1))
        m = re.search(r"n_threads\s*=\s*(\d+)", ln)
        if m and log_threads is None:
            log_threads = int(m.group(1))
        m = re.search(r"verbosity\s*=\s*(\d+)", ln)
        if m:
            verbosity = int(m.group(1))
        m = re.search(r"n_ctx_slot\s*=\s*(\d+)", ln) or re.search(r"\bn_ctx\s*=\s*(\d+)", ln)
        if m and n_ctx is None:
            n_ctx = int(m.group(1))
        m = re.search(r"\bK \((\w+)\).*?\bV \((\w+)\)", ln)
        if m and "KV" in ln:
            kv_k, kv_v = m.group(1), m.group(2)
        if "tensor overrides to CPU are used with mmap" in ln:
            mmap_override_warn = True
        if re.search(r"moe|expert", ln, re.I) and "print_timing" not in ln:
            moe_lines.append(ln.strip()[-200:])
        m = re.search(r"model params\s*=\s*([\d.]+\s*[BKM])", ln)
        if m:
            model_params = m.group(1)
        m = re.search(r"file size\s*=\s*([\d.]+\s*[GMK]i?B)", ln)
        if m:
            model_size_log = m.group(1)
        m = re.search(r"tensor\s+(\S+)\s+\(\S+\)\s+buffer type overridden to\s+(\S+)", ln)
        if m:
            overrides_log.append("%s=%s" % (m.group(1), m.group(2)))

    by_backend = {}
    for b in buffers:
        e = by_backend.setdefault(b["backend"], {"model": 0.0, "kv": 0.0, "compute": 0.0, "other": 0.0, "total": 0.0})
        k = b["kind"].lower()
        e[k if k in ("model", "kv", "compute") else "other"] += b["mib"]
        e["total"] += b["mib"]

    def is_gpu(name):
        if re.search(r"host|mapped", name, re.I):
            return False  # CUDA_Host = pinned system RAM
        return bool(re.match(r"^(CUDA|ROCm|Vulkan|SYCL|Metal|MUSA)\d*$", name, re.I))

    gpu_model = cpu_model = gpu_total = cpu_total = None
    if buffers:
        gpu_model = round(sum(v["model"] for k, v in by_backend.items() if is_gpu(k)), 2)
        cpu_model = round(sum(v["model"] for k, v in by_backend.items() if not is_gpu(k)), 2)
        gpu_total = round(sum(v["total"] for k, v in by_backend.items() if is_gpu(k)), 2)
        cpu_total = round(sum(v["total"] for k, v in by_backend.items() if not is_gpu(k)), 2)

    flags = {}
    try:
        with open(start_path, "r", encoding="utf-8", errors="replace") as f:
            flags = parse_launch_flags(f.read())
    except OSError:
        pass

    def f1(*names):
        v = _flag(flags, *names)
        return v[0] if v else None

    def fint(x):
        return int(x) if x is not None and re.match(r"^-?\d+$", str(x)) else None

    model_path = f1("-m", "--model")
    mmproj = f1("--mmproj")
    model_bytes, model_files = _model_files_size(model_path)
    mmproj_bytes = None
    if mmproj:
        try:
            mmproj_bytes = os.path.getsize(mmproj)
        except OSError:
            pass
    cpu_moe = ("--cpu-moe" in flags) or ("-cmoe" in flags)
    n_cpu_moe = f1("--n-cpu-moe", "-ncmoe")
    moe_cache = f1("--moe-cache-mib")
    moe_share = f1("--moe-cache-cpu-share")
    overrides = []
    for v in flags.get("-ot", []) + flags.get("--override-tensor", []):
        overrides.extend([x for x in ",".join(v).split(",") if x])
    if not overrides:
        overrides = overrides_log
    load_mode = f1("--load-mode") or ("none" if "--no-mmap" in flags else None)
    lazy = f1("--lazy-mode")
    threads = f1("-t", "--threads")
    threads_batch = f1("-tb", "--threads-batch")
    ngl = f1("-ngl", "--gpu-layers", "--n-gpu-layers")
    ctk = f1("-ctk", "--cache-type-k")
    ctv = f1("-ctv", "--cache-type-v")
    ctx_flag = f1("-c", "--ctx-size")
    spec_type = f1("--spec-type")
    spec_nmax = f1("--spec-draft-n-max")

    rules = []
    if ngl:
        rules.append({"tag": "-ngl %s" % ngl, "text": ("all layers assigned to GPU (MoE experts excepted by --cpu-moe)" if cpu_moe else "all layers assigned to GPU") if (fint(ngl) or 0) >= 99 else "%s layers on GPU" % ngl, "where": "gpu"})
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
        rules.append({"tag": "-ot %s" % ov, "text": "tensor override %s" % ov.replace("=", " -> "), "where": "cpu" if ov.upper().endswith("CPU") else "gpu"})
    if load_mode:
        rules.append({"tag": "--load-mode %s" % load_mode, "text": "weights memory-mapped from disk (OS page cache)" if load_mode == "mmap" else "load mode %s" % load_mode, "where": "cpu"})
    if lazy:
        rules.append({"tag": "--lazy-mode %s" % lazy, "text": "lazy tensor loading %s" % lazy, "where": "cpu"})
    if ctk or ctv or kv_k or kv_v:
        ctxv = n_ctx or fint(ctx_flag)
        rules.append({"tag": "KV %s / %s" % (kv_k or ctk or "f16", kv_v or ctv or "f16"),
                      "text": "KV cache K=%s V=%s%s" % (kv_k or ctk or "f16", kv_v or ctv or "f16", (", ctx %s" % format(ctxv, ",")) if ctxv else ""), "where": "gpu"})
    if spec_type:
        rules.append({"tag": spec_type, "text": "MTP speculative decoding, draft n-max %s" % (spec_nmax or "?"), "where": "gpu"})
    if threads or log_threads:
        rules.append({"tag": "-t %s / -tb %s" % (threads or log_threads, threads_batch or threads or log_threads),
                      "text": "%s CPU threads (batch %s)" % (threads or log_threads, threads_batch or threads or log_threads), "where": "cpu"})

    data = {
        "source_log": log_path,
        "source_flags": start_path if flags else None,
        "log_verbosity": verbosity,
        "buffers_logged": bool(buffers),
        "buffers": buffers,
        "by_backend": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in by_backend.items()},
        "gpu_model_mib": gpu_model, "cpu_model_mib": cpu_model,
        "gpu_total_mib": gpu_total, "cpu_total_mib": cpu_total,
        "gpu_model_pct": None, "cpu_model_pct": None,
        "offloaded_layers": offloaded, "n_layers": n_layers,
        "model_path": model_path,
        "model_file_mib": round(model_bytes / 1048576.0, 1) if model_bytes else None,
        "model_files": model_files,
        "mmproj_mib": round(mmproj_bytes / 1048576.0, 1) if mmproj_bytes else None,
        "model_params": model_params, "model_size_log": model_size_log,
        "cpu_moe": cpu_moe, "n_cpu_moe": fint(n_cpu_moe),
        "moe_cache_mib": float(moe_cache) if moe_cache and re.match(r"^[\d.]+$", moe_cache) else None,
        "moe_cache_cpu_share": moe_share,
        "tensor_overrides": overrides,
        "load_mode": load_mode,
        "lazy_mode": lazy,
        "mmap_override_warning": mmap_override_warn,
        "threads": fint(threads) if threads else log_threads,
        "threads_batch": fint(threads_batch),
        "log_threads": log_threads,
        "ngl": fint(ngl),
        "kv_k": kv_k or ctk, "kv_v": kv_v or ctv,
        "n_ctx": n_ctx or fint(ctx_flag),
        "spec_type": spec_type, "spec_draft_n_max": fint(spec_nmax),
        "batch": fint(f1("-b", "--batch-size")), "ubatch": fint(f1("-ub", "--ubatch-size")),
        "flash_attn": f1("-fa", "--flash-attn"),
        "moe_log_lines": moe_lines[:6],
        "rules": rules,
        "note": None if buffers else ("llama.cpp log verbosity is %s, so no per-backend buffer sizes were printed; placement is taken from the launch flags, model file size and live memory." % (verbosity if verbosity is not None else "unknown")),
    }
    if buffers and ((gpu_model or 0) + (cpu_model or 0)) > 0:
        tot = (gpu_model or 0) + (cpu_model or 0)
        data["gpu_model_pct"] = round((gpu_model or 0) / tot * 100, 1)
        data["cpu_model_pct"] = round((cpu_model or 0) / tot * 100, 1)
    _offload_cache["key"], _offload_cache["data"] = key, data
    return data

def collect_once(prev_state):
    t0 = time.time()
    gpu = read_gpu()
    proc = read_process()
    hstatus, hbody = http_json("/health", timeout=1.5)
    health = None
    if isinstance(hbody, dict):
        health = hbody.get("status")
    online = hstatus == 200
    loading = hstatus == 503
    props = read_props() if (online or loading) else props_cache["data"]
    slots = read_slots() if online else None
    log = parse_log(LOG_PATH, proc.get("running"))
    try:
        system = read_system(proc.get("pid"))
    except Exception as e:
        system = {"error": repr(e)}
    try:
        offload = parse_offload()
    except Exception as e:
        offload = {"error": repr(e)}

    # ---- state machine
    state = "IDLE"
    detail = ""
    slot = None
    if slots:
        slot = next((s for s in slots if s["is_processing"]), slots[0] if slots else None)
    if not proc.get("running") and not online and not loading:
        state, detail = "OFFLINE", "llama-server.exe not running"
    elif loading or (proc.get("running") and not online):
        state, detail = "STARTING", "loading model / HTTP not ready"
    else:
        if slot is not None and slots is not None:
            if slot["is_processing"]:
                nd = slot.get("n_decoded") or 0
                if nd > 0 or log.get("phase_from_log") == "GENERATING":
                    state = "GENERATING"
                else:
                    state = "PROMPT_EVAL"
            else:
                state = "IDLE"
        else:
            ph = log.get("phase_from_log")
            age = log.get("log_age_s")
            if ph == "GENERATING":
                # timing lines arrive ~every 3 s while generating
                state = "GENERATING" if (age is not None and age <= 8.0) else "IDLE"
            elif ph == "PROMPT_EVAL":
                state = "PROMPT_EVAL"
            else:
                state = "IDLE"
        if state == "GENERATING":
            detail = "decoding tokens"
        elif state == "PROMPT_EVAL":
            detail = "processing prompt"
        else:
            detail = "waiting for request"

    # task / progress
    task_id = None
    n_decoded = None
    prompt_progress = None
    ctx_used = None
    if slot is not None:
        task_id = slot.get("id_task")
        n_decoded = slot.get("n_decoded")
        ctx_used = slot.get("n_prompt_tokens")
        npt, npp = slot.get("n_prompt_tokens"), slot.get("n_prompt_tokens_processed")
        if state == "PROMPT_EVAL" and npt:
            prompt_progress = {"total": npt, "processed": npp, "cached": slot.get("n_prompt_tokens_cache")}
    if task_id is None or task_id < 0:
        if log.get("task_id") is not None and log.get("task_id") >= 0:
            task_id = log.get("task_id")

    n_gen = log.get("n_gen")
    if state == "PROMPT_EVAL" and log.get("phase_from_log") != "GENERATING":
        n_gen = 0
    if state == "PROMPT_EVAL" and n_decoded:
        n_gen = n_decoded
    if state == "GENERATING" and n_decoded is not None and (n_gen is None or n_decoded > n_gen):
        n_gen = n_decoded
    tg = log.get("tg")
    tg3 = log.get("tg_3s")
    live_tok = 0.0
    if state == "GENERATING":
        live_tok = tg3 if tg3 is not None else (tg or 0.0)
    if state in ("IDLE", "OFFLINE", "STARTING"):
        pass

    snap = {
        "ts": t0,
        "state": state,
        "detail": detail,
        "gpu": gpu,
        "process": proc,
        "llama": {
            "online": online,
            "health_status": hstatus,
            "health": health,
            "props": props,
            "slots": slots,
            "task_id": task_id,
            "n_gen": n_gen,
            "n_decoded": n_decoded,
            "tg": tg,
            "tg_3s": tg3,
            "live_tok_s": live_tok,
            "ctx_used": ctx_used,
            "prompt_progress": prompt_progress,
            "prompt_eval": log.get("prompt_eval"),
            "gen_eval": log.get("gen_eval"),
            "draft": log.get("draft"),
            "recent_tasks": log.get("recent_tasks"),
            "log_age_s": log.get("log_age_s"),
            "log_exists": log.get("log_exists"),
            "log_size": log.get("log_size"),
            "phase_from_log": log.get("phase_from_log"),
        },
        "logs": log.get("lines", []),
        "system": system,
        "offload": offload,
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


# ---------------------------------------------------------------- ntfy alerts
import glob

# Private ntfy topic comes from the NTFY_TOPIC env var (or ntfy.json); never hardcode it.
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "YOUR_NTFY_TOPIC")
NTFY_DEFAULT_URL = "https://ntfy.sh/" + NTFY_TOPIC
NTFY_CFG_PATH = os.path.join(BASE_DIR, "ntfy.json")
CLINE_SESSIONS_DIR = os.environ.get(
    "CLINE_SESSIONS_DIR",
    os.path.join(os.path.expanduser("~"), ".cline", "data", "sessions"),
)
RE_SRV_ERR = re.compile(r"E\s+srv\s+send_error:\s+task id\s*=\s*(-?\d+),\s*error:\s*(.+)")

ntfy_state = {
    "initialized": False,
    "seen_error_keys": set(),
    "seen_cline_ids": set(),
    "cline_file": None,
    "cline_mtime": 0.0,
    "cline_size": 0,
    "offline_since": None,
    "offline_notified": False,
    "was_online": False,
    "last_error_ts": 0.0,
    "last_sent": None,
    "last_title": None,
    "last_ok": None,
}

def load_ntfy_cfg():
    cfg = {
        "enabled": True,
        "url": NTFY_DEFAULT_URL,
        "cline_sessions_dir": CLINE_SESSIONS_DIR,
    }
    try:
        if os.path.exists(NTFY_CFG_PATH):
            with open(NTFY_CFG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
    except Exception:
        pass
    return cfg

def send_ntfy_sync(title, message, priority="default", tags="robot"):
    cfg = load_ntfy_cfg()
    if not cfg.get("enabled") or not cfg.get("url"):
        return False, "disabled"
    try:
        req = urllib.request.Request(
            cfg["url"],
            data=message.encode("utf-8"),
            method="POST",
            headers={
                "Title": str(title).replace("—", "-").replace("–", "-").encode("ascii", "ignore").decode("ascii"),
                "Priority": str(priority),
                "Tags": str(tags),
                "Content-Type": "text/plain; charset=utf-8",
            },
        )
        with urllib.request.urlopen(req, timeout=6.0) as r:
            ok = 200 <= r.status < 300
        ntfy_state["last_sent"] = time.time()
        ntfy_state["last_title"] = title
        ntfy_state["last_ok"] = ok
        return ok, "ok"
    except Exception as e:
        ntfy_state["last_sent"] = time.time()
        ntfy_state["last_title"] = title
        ntfy_state["last_ok"] = False
        return False, repr(e)

def send_ntfy_async(title, message, priority="default", tags="robot"):
    threading.Thread(
        target=send_ntfy_sync,
        args=(title, message, priority, tags),
        daemon=True,
    ).start()

def newest_cline_messages_file(sessions_dir):
    if not sessions_dir or not os.path.isdir(sessions_dir):
        return None, 0.0, 0
    best_path, best_mtime, best_size = None, 0.0, 0
    try:
        for p in glob.glob(os.path.join(sessions_dir, "*", "*.messages.json")):
            try:
                st = os.stat(p)
                if st.st_mtime > best_mtime:
                    best_path, best_mtime, best_size = p, st.st_mtime, st.st_size
            except OSError:
                pass
    except Exception:
        pass
    return best_path, best_mtime, best_size

QUESTION_TOOLS = {"ask_question", "ask_followup_question", "plan_mode_respond", "request_user_input"}

def inspect_cline_last_msg(path):
    """Return (msg_id, kind, preview) for the latest message in a Cline session file.
    kind is one of: 'error', 'question', 'turn_done', 'working', 'user', None.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None, None, ""
    msgs = data.get("messages") if isinstance(data, dict) else None
    if not msgs:
        return None, None, ""
    last = msgs[-1]
    if not isinstance(last, dict):
        return None, None, ""
    mid = str(last.get("id") or last.get("ts") or len(msgs))
    role = last.get("role")
    if role != "assistant":
        return mid, "user", ""
    content = last.get("content")
    has_tool_use = False
    question_text = None
    texts = []
    if isinstance(content, list):
        for c in content:
            if isinstance(c, dict):
                if c.get("type") == "tool_use":
                    has_tool_use = True
                    tname = str(c.get("name") or "")
                    if tname in QUESTION_TOOLS or tname.startswith("ask_") or "question" in tname:
                        inp = c.get("input") if isinstance(c.get("input"), dict) else {}
                        q = inp.get("question") or inp.get("response") or inp.get("prompt") or ""
                        opts = inp.get("options")
                        if isinstance(opts, list) and opts:
                            opt_labels = []
                            for o in opts[:4]:
                                if isinstance(o, dict):
                                    opt_labels.append(str(o.get("label") or o.get("title") or o.get("value") or ""))
                                else:
                                    opt_labels.append(str(o))
                            opt_str = " | ".join(x for x in opt_labels if x)
                            q = f"{q} [{opt_str}]" if opt_str else str(q)
                        question_text = re.sub(r"\s+", " ", str(q)).strip()
                elif c.get("type") == "text" and c.get("text"):
                    texts.append(str(c.get("text")))
    elif isinstance(content, str) and content.strip():
        texts.append(content)
    preview = re.sub(r"\s+", " ", " ".join(texts)).strip()
    if mid.startswith("error_"):
        return mid, "error", preview[:260]
    if question_text is not None:
        return mid, "question", (question_text or preview or "Cline is waiting for your answer.")[:300]
    if has_tool_use:
        return mid, "working", preview[:160]
    if preview:
        return mid, "turn_done", preview[:260]
    has_thinking = isinstance(content, list) and any(
        isinstance(c, dict) and c.get("type") == "thinking" for c in content
    )
    if has_thinking:
        return mid, "stalled", "Assistant finished with thinking only (no text or tool call) - send a short 'Continue' nudge in Cline."
    return mid, "working", ""

def check_ntfy_triggers(snap):
    cfg = load_ntfy_cfg()
    if not cfg.get("enabled"):
        return
    now = time.time()
    state = snap.get("state")
    lines = snap.get("logs") or []
    sessions_dir = cfg.get("cline_sessions_dir") or CLINE_SESSIONS_DIR

    # 1. Seed existing state on first poll so restarts never replay old alerts
    if not ntfy_state["initialized"]:
        for ln in lines:
            m = RE_SRV_ERR.search(ln)
            if m:
                ntfy_state["seen_error_keys"].add((m.group(1), m.group(2).strip()))
        cpath, cmtime, csize = newest_cline_messages_file(sessions_dir)
        if cpath:
            ntfy_state["cline_file"] = cpath
            ntfy_state["cline_mtime"] = cmtime
            ntfy_state["cline_size"] = csize
            mid, _, _ = inspect_cline_last_msg(cpath)
            if mid:
                ntfy_state["seen_cline_ids"].add(mid)
        ntfy_state["initialized"] = True
        if state in ("IDLE", "GENERATING", "PROMPT_EVAL"):
            ntfy_state["was_online"] = True
        return

    # 2. Exact Cline session check (turn_done = assistant text with no tool_use; error = id starts with error_)
    cpath, cmtime, csize = newest_cline_messages_file(sessions_dir)
    if cpath and (
        cpath != ntfy_state["cline_file"]
        or cmtime != ntfy_state["cline_mtime"]
        or csize != ntfy_state["cline_size"]
    ):
        ntfy_state["cline_file"] = cpath
        ntfy_state["cline_mtime"] = cmtime
        ntfy_state["cline_size"] = csize
        mid, kind, preview = inspect_cline_last_msg(cpath)
        if mid and mid not in ntfy_state["seen_cline_ids"]:
            ntfy_state["seen_cline_ids"].add(mid)
            if len(ntfy_state["seen_cline_ids"]) > 300:
                ntfy_state["seen_cline_ids"] = set(list(ntfy_state["seen_cline_ids"])[-150:])
            if kind == "error":
                if (now - ntfy_state["last_error_ts"]) > 8.0:
                    is_ctx = "exceeds the available context size" in preview.lower()
                    title = "Cline Needs Retry (Context Limit)" if is_ctx else "Cline Needs Retry"
                    body = preview or "Cline hit an API error and needs Retry."
                    ntfy_state["last_error_ts"] = now
                    send_ntfy_async(title, body, priority="high", tags="rotating_light,warning")
            elif kind == "question":
                send_ntfy_async(
                    "Cline Has a Question",
                    preview,
                    priority="high",
                    tags="question,bell",
                )
            elif kind == "stalled":
                send_ntfy_async(
                    "Cline Stalled (Thinking Only)",
                    preview,
                    priority="high",
                    tags="warning,hourglass",
                )
            elif kind == "turn_done":
                send_ntfy_async(
                    "Cline Done - Waiting for Prompt",
                    preview,
                    priority="default",
                    tags="white_check_mark",
                )

    # 3. Backup instant alert on new llama-server errors (deduped against Cline error_)
    for ln in lines:
        m = RE_SRV_ERR.search(ln)
        if m:
            key = (m.group(1), m.group(2).strip())
            if key not in ntfy_state["seen_error_keys"]:
                ntfy_state["seen_error_keys"].add(key)
                if len(ntfy_state["seen_error_keys"]) > 200:
                    ntfy_state["seen_error_keys"] = set(list(ntfy_state["seen_error_keys"])[-100:])
                if (now - ntfy_state["last_error_ts"]) > 8.0:
                    tid, err = key
                    is_ctx = "exceeds the available context size" in err.lower()
                    title = "Cline Needs Retry (Context Limit)" if is_ctx else "Cline Needs Retry (llama-server Error)"
                    body = f"Alienware task {tid}: {err}"
                    ntfy_state["last_error_ts"] = now
                    send_ntfy_async(title, body, priority="high", tags="rotating_light,warning")

    # 4. Track online/offline transitions
    if state in ("IDLE", "GENERATING", "PROMPT_EVAL"):
        ntfy_state["was_online"] = True
        ntfy_state["offline_since"] = None
        ntfy_state["offline_notified"] = False
    elif state == "OFFLINE" and ntfy_state["was_online"]:
        if ntfy_state["offline_since"] is None:
            ntfy_state["offline_since"] = now
        elif not ntfy_state["offline_notified"] and (now - ntfy_state["offline_since"]) >= 5.0:
            ntfy_state["offline_notified"] = True
            send_ntfy_async(
                "llama-server Offline on Alienware",
                "llama-server.exe stopped responding on 127.0.0.1:8080.",
                priority="high",
                tags="red_circle",
            )


# ---------------------------------------------------------------- signed webhook -> Grok Bot routine (Cline Watchdog)
import hashlib
import hmac
from datetime import datetime

WEBHOOK_CFG_PATH = os.path.join(BASE_DIR, "webhook.json")
WEBHOOK_DEFAULTS = {
    "signature_header": "X-Llama-Core-Signature",
    "cooldown_s": 1500,
    "loop_token_threshold": 8000,
    "loop_minutes_threshold": 20,
    "overnight_start_hour": 21,
    "overnight_end_hour": 9,
}
_webhook_cfg_cache = {"sig": None, "cfg": None}

webhook_state = {
    "last_sent": None,      # epoch
    "last_event": None,
    "last_ok": None,
    "sent_count": 0,
    "last_by_event": {},    # event -> epoch
    "loop_tasks": set(),    # task ids already alerted for loop_suspected
    "gen_task": None,
    "gen_since": None,
    "gen_last_seen": None,
    "last_task": None,
    "cline_activity": None, # epoch of last observed change in Cline .messages.json
    "cline_sig": None,
    "seen_cline_ids": set(),
    "seen_error_keys": set(),
    "initialized": False,
    "offline_since": None,
    "offline_notified": False,
    "was_online": False,
}

def load_webhook_cfg():
    """Load webhook.json (cached by mtime/size). Never returns secrets to callers outside this module."""
    try:
        st = os.stat(WEBHOOK_CFG_PATH)
        sig = (st.st_mtime, st.st_size)
    except OSError:
        _webhook_cfg_cache["sig"], _webhook_cfg_cache["cfg"] = None, None
        return None
    if _webhook_cfg_cache["sig"] == sig and _webhook_cfg_cache["cfg"] is not None:
        return _webhook_cfg_cache["cfg"]
    cfg = None
    try:
        with open(WEBHOOK_CFG_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict) and raw.get("url") and raw.get("secret") and raw.get("enabled", True):
            cfg = dict(WEBHOOK_DEFAULTS)
            cfg.update(raw)
    except Exception:
        cfg = None
    _webhook_cfg_cache["sig"], _webhook_cfg_cache["cfg"] = sig, cfg
    return cfg

def webhook_sign(secret, t, body_str):
    return hmac.new(secret.encode("utf-8"), ("%d.%s" % (int(t), body_str)).encode("utf-8"), hashlib.sha256).hexdigest()

def webhook_build_request(cfg, payload, t=None):
    """Return (body_bytes, headers) for a signed webhook POST."""
    body_str = json.dumps(payload, separators=(",", ":"))
    t = int(time.time()) if t is None else int(t)
    sig = webhook_sign(str(cfg["secret"]), t, body_str)
    headers = {
        str(cfg.get("signature_header") or "X-Llama-Core-Signature"): "t=%d,v1=%s" % (t, sig),
        "Content-Type": "application/json",
        "User-Agent": "LlamaCoreMonitor/1.0",
    }
    return body_str.encode("utf-8"), headers

def _webhook_post(cfg, payload, event):
    ok = False
    try:
        body, headers = webhook_build_request(cfg, payload)
        req = urllib.request.Request(str(cfg["url"]), data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=10.0) as r:
            ok = 200 <= r.status < 300
    except Exception:
        ok = False
    webhook_state["last_ok"] = ok

def send_webhook_async(cfg, payload, event):
    webhook_state["last_sent"] = time.time()
    webhook_state["last_event"] = event
    webhook_state["sent_count"] += 1
    threading.Thread(target=_webhook_post, args=(cfg, payload, event), daemon=True).start()

def is_overnight(hour, cfg):
    start = int(cfg.get("overnight_start_hour", 21))
    end = int(cfg.get("overnight_end_hour", 9))
    if start == end:
        return False
    if start > end:
        return hour >= start or hour < end
    return start <= hour < end

def _webhook_payload(event, reason, snap, now_dt, overnight, extra=None):
    L = snap.get("llama") or {}
    p = {
        "event": event,
        "reason": reason,
        "task_id": L.get("task_id"),
        "n_gen": L.get("n_gen"),
        "elapsed_min": None,
        "cline_file": os.path.basename(webhook_state["cline_sig"][0]) if webhook_state["cline_sig"] else None,
        "local_time": now_dt.isoformat(timespec="seconds"),
        "overnight": bool(overnight),
        "state": snap.get("state"),
        "source": "llama-core-monitor",
    }
    if extra:
        p.update(extra)
    return p

def _cooldown_ok(event, now, cfg):
    last = webhook_state["last_by_event"].get(event)
    return last is None or (now - last) >= float(cfg.get("cooldown_s", 1500))

def fire_webhook(event, reason, snap, now=None, extra=None, task_key=None):
    """Apply overnight gating + per-event cooldown (+ per-task dedupe for loops) and send."""
    cfg = load_webhook_cfg()
    if not cfg:
        return False
    now = time.time() if now is None else now
    now_dt = datetime.fromtimestamp(now).astimezone()
    overnight = is_overnight(now_dt.hour, cfg)
    if event == "turn_done" and not overnight:
        return False
    if event == "loop_suspected" and task_key is not None and task_key in webhook_state["loop_tasks"]:
        return False
    if not _cooldown_ok(event, now, cfg):
        return False
    webhook_state["last_by_event"][event] = now
    if event == "loop_suspected" and task_key is not None:
        webhook_state["loop_tasks"].add(task_key)
        if len(webhook_state["loop_tasks"]) > 200:
            webhook_state["loop_tasks"] = set(list(webhook_state["loop_tasks"])[-100:])
    send_webhook_async(cfg, _webhook_payload(event, reason, snap, now_dt, overnight, extra), event)
    return True

def check_webhook_triggers(snap, now=None):
    now = time.time() if now is None else now
    cfg = load_webhook_cfg()
    state = snap.get("state")
    L = snap.get("llama") or {}
    lines = snap.get("logs") or []
    ncfg = load_ntfy_cfg()
    sessions_dir = ncfg.get("cline_sessions_dir") or CLINE_SESSIONS_DIR
    cpath, cmtime, csize = newest_cline_messages_file(sessions_dir)

    # Cline activity = any change to the newest .messages.json
    csig = (cpath, cmtime, csize) if cpath else None
    cline_changed = csig is not None and csig != webhook_state["cline_sig"]
    if webhook_state["cline_activity"] is None:
        webhook_state["cline_activity"] = now
    if cline_changed:
        if webhook_state["cline_sig"] is not None:
            webhook_state["cline_activity"] = now
        webhook_state["cline_sig"] = csig

    # Track current llama task + continuous generation window
    task_id = L.get("task_id")
    if task_id is not None and task_id >= 0 and task_id != webhook_state["last_task"]:
        webhook_state["last_task"] = task_id
    if state == "GENERATING" and task_id is not None and task_id >= 0:
        if webhook_state["gen_task"] != task_id or webhook_state["gen_since"] is None:
            webhook_state["gen_task"] = task_id
            webhook_state["gen_since"] = now
        webhook_state["gen_last_seen"] = now
    elif webhook_state["gen_last_seen"] is not None and (now - webhook_state["gen_last_seen"]) > 30.0:
        webhook_state["gen_task"] = None
        webhook_state["gen_since"] = None

    if not webhook_state["initialized"]:
        for ln in lines:
            m = RE_SRV_ERR.search(ln)
            if m:
                webhook_state["seen_error_keys"].add((m.group(1), m.group(2).strip()))
        if cpath:
            mid, _, _ = inspect_cline_last_msg(cpath)
            if mid:
                webhook_state["seen_cline_ids"].add(mid)
        webhook_state["initialized"] = True
        if state in ("IDLE", "GENERATING", "PROMPT_EVAL"):
            webhook_state["was_online"] = True
        # a task already generating at startup: start its clock now
        return

    if not cfg:
        # still track seen ids so enabling later doesn't replay history
        if cline_changed and cpath:
            mid, _, _ = inspect_cline_last_msg(cpath)
            if mid:
                webhook_state["seen_cline_ids"].add(mid)
        return

    # Cline session events
    if cline_changed and cpath:
        mid, kind, preview = inspect_cline_last_msg(cpath)
        if mid and mid not in webhook_state["seen_cline_ids"]:
            webhook_state["seen_cline_ids"].add(mid)
            if len(webhook_state["seen_cline_ids"]) > 300:
                webhook_state["seen_cline_ids"] = set(list(webhook_state["seen_cline_ids"])[-150:])
            if kind == "error":
                fire_webhook("retry", "Cline error: " + (preview or "Cline hit an API error and needs Retry."), snap, now)
            elif kind == "stalled":
                fire_webhook("stalled", preview or "Cline finished with thinking only.", snap, now)
            elif kind == "turn_done":
                fire_webhook("turn_done", "Cline finished its turn: " + (preview or "")[:200], snap, now)

    # llama-server error lines
    for ln in lines:
        m = RE_SRV_ERR.search(ln)
        if m:
            key = (m.group(1), m.group(2).strip())
            if key not in webhook_state["seen_error_keys"]:
                webhook_state["seen_error_keys"].add(key)
                if len(webhook_state["seen_error_keys"]) > 200:
                    webhook_state["seen_error_keys"] = set(list(webhook_state["seen_error_keys"])[-100:])
                fire_webhook("retry", "llama-server error on task %s: %s" % key, snap, now)

    # offline >= 5 s
    if state in ("IDLE", "GENERATING", "PROMPT_EVAL"):
        webhook_state["was_online"] = True
        webhook_state["offline_since"] = None
        webhook_state["offline_notified"] = False
    elif state == "OFFLINE" and webhook_state["was_online"]:
        if webhook_state["offline_since"] is None:
            webhook_state["offline_since"] = now
        elif not webhook_state["offline_notified"] and (now - webhook_state["offline_since"]) >= 5.0:
            webhook_state["offline_notified"] = True
            fire_webhook("retry", "llama-server.exe stopped responding on 127.0.0.1:8080.", snap, now)

    # loop_suspected
    if state == "GENERATING" and webhook_state["gen_task"] is not None and webhook_state["gen_since"] is not None:
        tid = webhook_state["gen_task"]
        n_gen = L.get("n_gen") or 0
        since = max(webhook_state["gen_since"], webhook_state["cline_activity"] or 0)
        quiet_min = (now - since) / 60.0
        gen_min = (now - webhook_state["gen_since"]) / 60.0
        tok_thr = float(cfg.get("loop_token_threshold", 8000))
        min_thr = float(cfg.get("loop_minutes_threshold", 20))
        reason = None
        if n_gen >= tok_thr:
            reason = "task %s generated %d tokens in one turn (>= %d)" % (tid, n_gen, int(tok_thr))
        elif quiet_min >= min_thr:
            reason = "task %s generating for %.1f min with no new Cline message/tool call (>= %d min)" % (tid, quiet_min, int(min_thr))
        if reason:
            fire_webhook("loop_suspected", reason, snap, now,
                         extra={"elapsed_min": round(gen_min, 1), "quiet_min": round(quiet_min, 1), "task_id": tid},
                         task_key=tid)

def webhook_status():
    cfg = load_webhook_cfg()
    ls = webhook_state["last_sent"]
    return {
        "enabled": bool(cfg),
        "last_sent": datetime.fromtimestamp(ls).astimezone().isoformat(timespec="seconds") if ls else None,
        "last_event": webhook_state["last_event"],
        "last_ok": webhook_state["last_ok"],
        "cooldown_s": int(cfg.get("cooldown_s", 1500)) if cfg else int(WEBHOOK_DEFAULTS["cooldown_s"]),
    }


# ---------------------------------------------------------------- turn token breakdown (Cline session)
_turn_cache = {"sig": None, "data": None}
DOUBT_RE = re.compile(r"\b(wait|hmm+|actually|hold on|second[- ]guess(?:ing)?)\b", re.I)

def _block_chars(c):
    """Return (category, chars) for one Cline content block."""
    if not isinstance(c, dict):
        return None, 0
    t = c.get("type")
    if t == "thinking":
        return "thinking", len(str(c.get("thinking") or c.get("text") or ""))
    if t == "text":
        return "text", len(str(c.get("text") or ""))
    if t == "tool_use":
        try:
            n = len(json.dumps(c.get("input"), separators=(",", ":"), ensure_ascii=False)) if c.get("input") is not None else 0
        except Exception:
            n = len(str(c.get("input")))
        return "tool", n + len(str(c.get("name") or ""))
    return None, 0

def _split_tokens(total, parts):
    """Distribute integer total proportionally across parts (largest remainder)."""
    s = sum(parts)
    if s <= 0:
        return [0] * len(parts)
    raw = [total * p / s for p in parts]
    out = [int(x) for x in raw]
    rem = total - sum(out)
    order = sorted(range(len(parts)), key=lambda i: raw[i] - out[i], reverse=True)
    for i in order[:max(0, rem)]:
        out[i] += 1
    return out

def _assistant_turn(msg):
    content = msg.get("content")
    chars = {"thinking": 0, "tool": 0, "text": 0}
    doubt = 0
    tools = []
    if isinstance(content, list):
        for c in content:
            cat, n = _block_chars(c)
            if cat:
                chars[cat] += n
            if cat == "thinking" and isinstance(c, dict):
                doubt += len(DOUBT_RE.findall(str(c.get("thinking") or c.get("text") or "")))
            if cat == "tool" and isinstance(c, dict) and c.get("name"):
                tools.append(str(c.get("name")))
    elif isinstance(content, str):
        chars["text"] = len(content)
    usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else {}
    out_tok = usage.get("output_tokens", msg.get("output_tokens"))
    try:
        out_tok = int(out_tok) if out_tok is not None else None
    except (TypeError, ValueError):
        out_tok = None
    parts = [chars["thinking"], chars["tool"], chars["text"]]
    if out_tok is not None and out_tok > 0:
        total = out_tok
        th, tl, tx = _split_tokens(total, parts) if sum(parts) else (0, 0, total)
    else:
        th, tl, tx = [int(round(p / 4.0)) for p in parts]
        total = th + tl + tx
    return {
        "total_tok": total, "thinking_tok": th, "tool_tok": tl, "text_tok": tx,
        "doubt_hits": doubt, "tool_names": tools[:6],
        "ts": msg.get("ts"),
        "estimated": out_tok is None,
    }

def parse_turn_tokens(sessions_dir=None):
    if sessions_dir is None:
        cfg = load_ntfy_cfg()
        sessions_dir = cfg.get("cline_sessions_dir") or CLINE_SESSIONS_DIR
    path, mtime, size = newest_cline_messages_file(sessions_dir)
    sig = (path, mtime, size)
    if _turn_cache["sig"] == sig and _turn_cache["data"] is not None:
        return _turn_cache["data"]
    data = {"file": os.path.basename(path) if path else None, "turns": 0, "assistant_turns": [],
            "session_totals": {"turns": 0, "total_tok": 0, "thinking_tok": 0, "tool_tok": 0, "text_tok": 0},
            "usage_available": False}
    if path:
        try:
            with open(path, "r", encoding="utf-8") as f:
                doc = json.load(f)
            msgs = doc.get("messages") if isinstance(doc, dict) else doc
            turns = []
            for msg in msgs or []:
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    turns.append(_assistant_turn(msg))
            st = data["session_totals"]
            st["turns"] = len(turns)
            for t in turns:
                for k in ("total_tok", "thinking_tok", "tool_tok", "text_tok"):
                    st[k] += t[k]
            data["turns"] = len(turns)
            data["assistant_turns"] = turns
            data["usage_available"] = any(not t["estimated"] for t in turns)
        except Exception as e:
            data["error"] = repr(e)
    _turn_cache["sig"], _turn_cache["data"] = sig, data
    return data

def turn_tokens_snapshot(snap):
    d = parse_turn_tokens()
    turns = d.get("assistant_turns") or []
    L = snap.get("llama") or {}
    state = snap.get("state")
    live = state == "GENERATING"
    n_gen = L.get("n_gen") if live else 0
    wcfg = load_webhook_cfg()
    limit = int((wcfg or {}).get("loop_token_threshold", 8000))
    last = turns[-1] if turns else None
    recent = [{k: t[k] for k in ("total_tok", "thinking_tok", "tool_tok", "text_tok", "doubt_hits")} for t in turns[-8:]]
    return {
        "live_active": bool(live),
        "live_n_gen": int(n_gen or 0),
        "live_task_id": L.get("task_id") if live else None,
        "watchdog_limit": limit,
        "last_turn": last,
        "recent_turns": recent,
        "session_totals": d.get("session_totals"),
        "cline_file": d.get("file"),
        "usage_available": d.get("usage_available"),
    }

def collector():
    global snapshot
    prev = "STARTING"
    while True:
        try:
            snap = collect_once(prev)
            check_ntfy_triggers(snap)
            try:
                check_webhook_triggers(snap)
            except Exception as e:
                snap["webhook_error"] = repr(e)
            cfg = load_ntfy_cfg()
            snap["ntfy"] = {
                "enabled": bool(cfg.get("enabled")),
                "mode": "cline_session",
                "cline_file": os.path.basename(ntfy_state["cline_file"]) if ntfy_state["cline_file"] else None,
                "last_sent": ntfy_state["last_sent"],
                "last_title": ntfy_state["last_title"],
                "last_ok": ntfy_state["last_ok"],
            }
            snap["webhook"] = webhook_status()
            try:
                snap["turn_tokens"] = turn_tokens_snapshot(snap)
            except Exception as e:
                snap["turn_tokens"] = {"error": repr(e)}
            prev = snap["state"]
        except Exception as e:
            snap = dict(snapshot)
            snap["collector_error"] = repr(e)
        with lock:
            snapshot = snap
        time.sleep(POLL)

# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "LlamaMonitor/1.0"

    def log_message(self, fmt, *args):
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
        elif path == "/api/telemetry":
            with lock:
                data = snapshot
            self._send(200, json.dumps(data, default=str).encode("utf-8"), "application/json")
        elif path == "/api/ntfy-test":
            ok, msg = send_ntfy_sync(
                "Alienware Monitor Connected",
                "ntfy alerts are live for Cline retry errors and step completions.",
                priority="default",
                tags="rocket",
            )
            self._send(200 if ok else 502, json.dumps({"ok": ok, "detail": msg}).encode("utf-8"), "application/json")
        else:
            self._send(404, b"not found", "text/plain")

def port_free(p):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((HOST, p))
        return True
    except OSError:
        return False
    finally:
        s.close()

def already_running(p):
    try:
        with urllib.request.urlopen("http://%s:%d/api/telemetry" % (HOST, p), timeout=1.5) as r:
            d = json.loads(r.read().decode())
            return "state" in d
    except Exception:
        return False

def main():
    port = None
    # Probe HTTP first: on Windows SO_REUSEADDR can let a second bind succeed on a busy port.
    for p in PORT_CANDIDATES:
        if already_running(p):
            print("Monitor already running at http://%s:%d" % (HOST, p), flush=True)
            with open(os.path.join(BASE_DIR, "port.txt"), "w") as f:
                f.write(str(p))
            return
    for p in PORT_CANDIDATES:
        if port_free(p):
            port = p
            break
        if already_running(p):
            print("Monitor already running at http://%s:%d" % (HOST, p), flush=True)
            with open(os.path.join(BASE_DIR, "port.txt"), "w") as f:
                f.write(str(p))
            return
    if port is None:
        print("No free port", flush=True)
        sys.exit(1)
    with open(os.path.join(BASE_DIR, "port.txt"), "w") as f:
        f.write(str(port))
    threading.Thread(target=collector, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, port), Handler)
    srv.daemon_threads = True
    print("Llama monitor serving http://%s:%d" % (HOST, port), flush=True)
    srv.serve_forever()

if __name__ == "__main__":
    main()
