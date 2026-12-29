# -*- coding: utf-8 -*-
"""ComfyUI backend: FLUX.2 klein 4B (distilled, 4-step) + Limbicnation
pixel-art LoRA, served by a local ComfyUI at http://127.0.0.1:8188.

Post-processing mirrors D:\\LLM\\art-gen\\bake_art.py output conventions
(raw / cutout / snapped / banded under the run's output dir, crisp 64x64
RGBA snapped sprites) but removes the near-white FLUX background with a
border flood-fill instead of rembg, so light interior pixels (skulls,
eyes, highlights) enclosed by the sprite outline are preserved.
Pure stdlib + Pillow + numpy.
"""
from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

DEFAULT_COMFY_URL = os.environ.get("SPRITE_CODEX_COMFY_URL", "http://127.0.0.1:8188")
DEFAULT_COMFY_DIR = os.environ.get("SPRITE_CODEX_COMFY_DIR", r"D:\LLM\ComfyUI")
WORKFLOW_NAME = "flux2_klein_pixel_art_api.json"

# Keep the 7.5 GB Qwen3 text encoder on CPU so the 7.2 GB FLUX.2 klein
# diffusion model stays resident in the 12 GB VRAM. Loading both on the GPU
# forces a swap on every new prompt and, on Windows WDDM, spills into shared
# system RAM around 11.3 GB and stalls CUDA (run 20261226_163844).
TEXT_ENCODER_DEVICE = os.environ.get("SPRITE_CODEX_COMFY_CLIP_DEVICE", "cpu")
# Extra VRAM (GB) reserved for the OS / other apps when the harness auto-starts ComfyUI.
RESERVE_VRAM_GB = os.environ.get("SPRITE_CODEX_COMFY_RESERVE_VRAM", "1.5")


def default_render_timeout() -> float:
    """Per-sprite render timeout in seconds (SPRITE_CODEX_COMFY_TIMEOUT, default 120)."""
    try:
        v = float(os.environ.get("SPRITE_CODEX_COMFY_TIMEOUT", "120"))
    except ValueError:
        v = 120.0
    return v if v > 0 else 120.0

GENERATOR_SDXL = "sdxl"
GENERATOR_COMFY = "comfyui_flux2_klein"
GENERATORS = (GENERATOR_SDXL, GENERATOR_COMFY)
GENERATOR_LABELS = {GENERATOR_SDXL: "SDXL (diffusers)",
                    GENERATOR_COMFY: "ComfyUI \u00b7 FLUX.2 klein 4B"}
GENERATOR_BADGES = {GENERATOR_SDXL: "SDXL", GENERATOR_COMFY: "FLUX.2"}
DEFAULT_GENERATOR = GENERATOR_SDXL

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0
DETACHED_PROCESS = 0x00000008 if IS_WIN else 0
CREATE_NEW_PROCESS_GROUP = 0x00000200 if IS_WIN else 0


class ComfyError(RuntimeError):
    pass


def normalize_generator(value) -> str:
    """Canonical generator id; None/"" -> "sdxl". Raises ValueError."""
    if value in (None, ""):
        return DEFAULT_GENERATOR
    g = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "sdxl": GENERATOR_SDXL, "diffusers": GENERATOR_SDXL,
        "sdxl_diffusers": GENERATOR_SDXL,
        "comfyui_flux2_klein": GENERATOR_COMFY, "comfyui": GENERATOR_COMFY,
        "comfy": GENERATOR_COMFY, "flux2": GENERATOR_COMFY,
        "flux2_klein": GENERATOR_COMFY,
    }
    if g not in aliases:
        raise ValueError(f"unknown generator '{value}' (use sdxl or comfyui_flux2_klein)")
    return aliases[g]

# Verified distilled FLUX.2 klein 4B + Limbicnation pixel-art API workflow
# (D:\LLM\ComfyUI\workflows\flux2_klein_pixel_art_api.json): 512x512, 4 steps,
# cfg 1, euler. Used when the on-disk workflow file is not present.
WORKFLOW_TEMPLATE = {
    "1": {"class_type": "UNETLoader",
          "inputs": {"unet_name": "flux-2-klein-4b.safetensors", "weight_dtype": "default"},
          "_meta": {"title": "FLUX.2 klein 4B (distilled)"}},
    "2": {"class_type": "CLIPLoader",
          "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "flux2", "device": "cpu"},
          "_meta": {"title": "Qwen3 4B text encoder"}},
    "3": {"class_type": "VAELoader",
          "inputs": {"vae_name": "flux2-vae.safetensors"},
          "_meta": {"title": "FLUX.2 VAE"}},
    "4": {"class_type": "LoraLoaderModelOnly",
          "inputs": {"model": ["1", 0],
                     "lora_name": "limbicnation_pixel_art_lora_comfyui_fixed.safetensors",
                     "strength_model": 1},
          "_meta": {"title": "Pixel-art sprite LoRA (Limbicnation, ComfyUI-fixed)"}},
    "5": {"class_type": "CLIPTextEncode",
          "inputs": {"clip": ["2", 0],
                     "text": "pixel art sprite, a brave knight in shining armor holding a sword and shield, game asset, transparent background"},
          "_meta": {"title": "Prompt (trigger: 'pixel art sprite')"}},
    "6": {"class_type": "ConditioningZeroOut",
          "inputs": {"conditioning": ["5", 0]},
          "_meta": {"title": "Negative (zeroed, distilled cfg=1)"}},
    "7": {"class_type": "EmptyFlux2LatentImage",
          "inputs": {"width": 512, "height": 512, "batch_size": 1}},
    "8": {"class_type": "Flux2Scheduler",
          "inputs": {"steps": 4, "width": 512, "height": 512}},
    "9": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
    "10": {"class_type": "RandomNoise", "inputs": {"noise_seed": 42}},
    "11": {"class_type": "CFGGuider",
           "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "cfg": 1}},
    "12": {"class_type": "SamplerCustomAdvanced",
           "inputs": {"noise": ["10", 0], "guider": ["11", 0], "sampler": ["9", 0],
                      "sigmas": ["8", 0], "latent_image": ["7", 0]}},
    "13": {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["3", 0]}},
    "14": {"class_type": "SaveImage",
           "inputs": {"images": ["13", 0], "filename_prefix": "flux2_klein_pixel_art"}},
}

TRIGGER_PREFIX = "pixel art sprite"
TRIGGER_SUFFIX = "game asset, transparent background"
# Tile/backdrop assets are fully opaque frames, not cutout sprites: the
# wrapper drops the "sprite" framing and the transparent-background demand.
TRIGGER_PREFIX_OPAQUE = "pixel art"
TRIGGER_SUFFIX_OPAQUE = "game asset"

# Per-entry render modes (SH3). Entries without render_mode, or with
# "transparent_cutout", keep the classic cutout path byte-for-byte.
RENDER_MODE_TILE = "opaque_full_bleed_tile"
RENDER_MODE_FRAME = "opaque_full_frame"
RENDER_MODE_CUTOUT = "transparent_cutout"
TILE_RENDER_MODES = (RENDER_MODE_TILE, RENDER_MODE_FRAME)


def is_tile_render_mode(render_mode) -> bool:
    """True for opaque_full_bleed_tile / opaque_full_frame entries."""
    return str(render_mode or "").strip().lower() in TILE_RENDER_MODES


# ---------------------------------------------------------------- HTTP helpers
def _base(url: str) -> str:
    return str(url or DEFAULT_COMFY_URL).rstrip("/")


def _request(url: str, data: bytes | None = None, timeout: float = 10.0):
    headers = {"Accept": "*/*"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return getattr(r, "status", 200), r.read()


def _get_json_api(base: str, path: str, timeout: float):
    """GET /api/<path>, falling back to /<path> for older ComfyUI builds."""
    last = None
    for prefix in ("/api/", "/"):
        try:
            code, raw = _request(base + prefix + path, timeout=timeout)
            return code, json.loads(raw.decode("utf-8", "replace") or "null")
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code != 404:
                raise
    raise last if last is not None else ComfyError("no response")


def _post_api(base: str, path: str, payload: dict, timeout: float):
    body = json.dumps(payload).encode("utf-8")
    last = None
    for prefix in ("/api/", "/"):
        try:
            return _request(base + prefix + path, data=body, timeout=timeout)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code != 404:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:500]
                except Exception:  # noqa: BLE001
                    pass
                raise ComfyError(f"ComfyUI POST /{path} failed: HTTP {exc.code} {detail}") from exc
    raise ComfyError(f"ComfyUI POST /{path} not found") from last


# ---------------------------------------------------------------- health / lifecycle
def check_comfy_health(comfy_url: str = DEFAULT_COMFY_URL, timeout: float = 2.5) -> dict:
    """Probe ComfyUI /api/system_stats. Returns
    {ok, status: "up"|"offline", version, gpu, url, message}."""
    base = _base(comfy_url)
    res = {"ok": False, "status": "offline", "version": None, "gpu": None,
           "url": base, "message": "Offline \u2014 auto-starts on run"}
    try:
        code, data = _get_json_api(base, "system_stats", timeout)
    except Exception as exc:  # noqa: BLE001
        res["message"] = f"Offline \u2014 auto-starts on run ({type(exc).__name__})"
        return res
    if code != 200 or not isinstance(data, dict):
        res["message"] = f"Offline \u2014 auto-starts on run (HTTP {code})"
        return res
    system = data.get("system") if isinstance(data.get("system"), dict) else {}
    version = system.get("comfyui_version") or data.get("comfyui_version")
    gpu = None
    devices = data.get("devices")
    if isinstance(devices, list) and devices and isinstance(devices[0], dict):
        gpu = devices[0].get("name")
    res.update(ok=True, status="up", version=str(version) if version else None,
               gpu=str(gpu) if gpu else None)
    bits = [b for b in (f"ComfyUI {version}" if version else "", gpu or "") if b]
    res["message"] = "Up" + (" \u00b7 " + " \u00b7 ".join(bits) if bits else "")
    return res


# ---------------------------------------------------------------- seamless tiles
TILE_NODE_FILE = "sprite_codex_tiles.py"
TILE_NODE_SRC = Path(__file__).resolve().parent / "comfy_nodes" / TILE_NODE_FILE
TILE_MODEL_NODE = "SpriteCodexTileModel"
TILE_DECODE_NODE = "SpriteCodexWrapDecode"
# More steps than the sprite default give the per-step roll more offsets.
TILE_STEPS = 8
TILE_DECODE_PAD = 6
BACKDROP_LONG_SIDE = 1024
_tile_node_cache: dict = {}


def install_tile_nodes(comfy_dir: str = DEFAULT_COMFY_DIR) -> bool:
    """Copy the harness's seamless-tile node file into ComfyUI/custom_nodes.
    Returns True when the file was created or changed."""
    root = Path(comfy_dir)
    if not (root / "main.py").is_file() or not TILE_NODE_SRC.is_file():
        return False
    dst = root / "custom_nodes" / TILE_NODE_FILE
    data = TILE_NODE_SRC.read_bytes()
    try:
        if dst.is_file() and dst.read_bytes() == data:
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        return True
    except OSError:
        return False


def tile_nodes_available(comfy_url: str = DEFAULT_COMFY_URL, refresh: bool = False) -> bool:
    """True when the running ComfyUI has loaded the seamless-tile nodes."""
    base = _base(comfy_url)
    if not refresh and _tile_node_cache.get(base):
        return True
    ok = False
    try:
        _, info = _get_json_api(base, "object_info/" + TILE_MODEL_NODE, 10.0)
        ok = isinstance(info, dict) and TILE_MODEL_NODE in info
    except Exception:  # noqa: BLE001
        ok = False
    _tile_node_cache[base] = ok
    return ok


def _find_node(wf: dict, class_type: str):
    for nid, n in wf.items():
        if isinstance(n, dict) and n.get("class_type") == class_type:
            return nid, n
    return None, None


def make_seamless_workflow(wf: dict, seed: int, steps: int = TILE_STEPS) -> dict:
    """Insert the per-step latent roll before the guider and swap the VAE
    decode for the circular-padded one. Returns the same dict, modified."""
    _, guider = _find_node(wf, "CFGGuider")
    did, dec = _find_node(wf, "VAEDecode")
    _, sched = _find_node(wf, "Flux2Scheduler")
    if guider is None or dec is None or sched is None:
        raise ComfyError("workflow is missing CFGGuider, VAEDecode or Flux2Scheduler")
    nid = "sc_tile_model"
    wf[nid] = {"class_type": TILE_MODEL_NODE,
               "inputs": {"model": guider["inputs"]["model"], "seed": int(seed)},
               "_meta": {"title": "Seamless tile roll"}}
    guider["inputs"]["model"] = [nid, 0]
    sched["inputs"]["steps"] = max(int(sched["inputs"].get("steps") or 0), int(steps))
    wf[did] = {"class_type": TILE_DECODE_NODE,
               "inputs": {"samples": dec["inputs"]["samples"], "vae": dec["inputs"]["vae"],
                          "pad": TILE_DECODE_PAD},
               "_meta": {"title": "Wrap-around VAE decode"}}
    return wf


def backdrop_render_size(size=(256, 144), long_side: int = BACKDROP_LONG_SIDE):
    """FLUX-valid (multiples of 16) render size with the target's aspect
    ratio, e.g. 256x144 -> 1024x576."""
    tw, th = int(size[0]), int(size[1])
    if tw <= 0 or th <= 0:
        return 512, 512
    scale = long_side / max(tw, th)
    w = max(256, int(round(tw * scale / 16.0)) * 16)
    h = max(256, int(round(th * scale / 16.0)) * 16)
    return w, h


def ensure_comfy_running(comfy_url: str = DEFAULT_COMFY_URL,
                         comfy_dir: str = DEFAULT_COMFY_DIR,
                         wait_s: float = 45.0, log=None) -> dict:
    """Health if ComfyUI is up; otherwise start it detached (when the local
    install exists) and poll /api/system_stats until ready or wait_s."""
    info = check_comfy_health(comfy_url)
    if info.get("ok"):
        info["started"] = False
        return info
    root = Path(comfy_dir)
    py = root / ".venv" / "Scripts" / "python.exe"
    if not py.exists() and (root / ".venv" / "bin" / "python").exists():
        py = root / ".venv" / "bin" / "python"
    main = root / "main.py"
    if not (py.exists() and main.exists()):
        info["started"] = False
        info["message"] = f"ComfyUI offline and install not found at {root}"
        return info
    install_tile_nodes(comfy_dir)
    parsed = urllib.parse.urlparse(_base(comfy_url))
    host = parsed.hostname or "127.0.0.1"
    port = str(parsed.port or 8188)
    if log:
        log(f"ComfyUI offline; starting {main} on {host}:{port}")
    try:
        logf = open(root / "comfyui-harness.log", "ab")
    except OSError:
        logf = subprocess.DEVNULL
    kwargs = {}
    if IS_WIN:
        kwargs["creationflags"] = CREATE_NO_WINDOW | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        cmd = [str(py), str(main), "--listen", host, "--port", port]
        if str(RESERVE_VRAM_GB).strip():
            cmd += ["--reserve-vram", str(RESERVE_VRAM_GB).strip()]
        subprocess.Popen(cmd,
                         cwd=str(root), stdout=logf, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, close_fds=True, **kwargs)
    except Exception as exc:  # noqa: BLE001
        info["started"] = False
        info["message"] = f"failed to start ComfyUI: {exc}"
        return info
    finally:
        if hasattr(logf, "close"):
            try:
                logf.close()
            except Exception:  # noqa: BLE001
                pass
    deadline = time.time() + float(wait_s)
    while time.time() < deadline:
        time.sleep(1.0)
        info = check_comfy_health(comfy_url)
        if info.get("ok"):
            info["started"] = True
            return info
    info["started"] = True
    info["message"] = f"ComfyUI did not become ready within {int(wait_s)}s"
    return info


def free_comfy_vram(comfy_url: str = DEFAULT_COMFY_URL, timeout: float = 10.0) -> bool:
    """Ask ComfyUI to unload models and free VRAM (POST /api/free)."""
    try:
        code, _ = _post_api(_base(comfy_url), "free",
                            {"unload_models": True, "free_memory": True}, timeout)
        return 200 <= int(code) < 300
    except Exception:  # noqa: BLE001
        return False


def find_comfy_pids(comfy_url: str = DEFAULT_COMFY_URL, comfy_dir: str = DEFAULT_COMFY_DIR) -> list:
    """PIDs of the local ComfyUI main.py serving comfy_url's port."""
    if not IS_WIN:
        return []
    parsed = urllib.parse.urlparse(_base(comfy_url))
    if (parsed.hostname or "") not in ("127.0.0.1", "localhost"):
        return []
    port = int(parsed.port or 8188)
    try:
        table = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                               timeout=30, creationflags=CREATE_NO_WINDOW).stdout
        listeners = netstat_listeners(table, port)
        if not listeners:
            return []
        flt = " or ".join(f"ProcessId={p}" for p in listeners)
        ps = ("Get-CimInstance Win32_Process -Filter '%s' | ForEach-Object { "
              "Write-Output ($_.ProcessId.ToString() + '|' + $_.CommandLine) }" % flt)
        out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=30,
                             creationflags=CREATE_NO_WINDOW).stdout
    except Exception:  # noqa: BLE001
        return []
    return parse_comfy_pids(out, comfy_dir)


def netstat_listeners(table: str, port: int) -> list:
    """PIDs listening on `port` in `netstat -ano` output."""
    pids = []
    for line in str(table or "").splitlines():
        parts = line.split()
        if (len(parts) == 5 and parts[3].upper() == "LISTENING"
                and parts[1].rsplit(":", 1)[-1] == str(port) and parts[4].isdigit()):
            pid = int(parts[4])
            if pid not in pids:
                pids.append(pid)
    return pids


def parse_comfy_pids(listing: str, comfy_dir: str = DEFAULT_COMFY_DIR) -> list:
    """Keep only listeners whose command line is this ComfyUI's main.py."""
    root = str(comfy_dir).replace("/", "\\").rstrip("\\").lower()
    pids = []
    for line in str(listing or "").splitlines():
        pid, _, cmd = line.strip().partition("|")
        c = cmd.replace("/", "\\").lower()
        if pid.isdigit() and "main.py" in c and root in c:
            pids.append(int(pid))
    return pids


def stop_comfy(comfy_url: str = DEFAULT_COMFY_URL, comfy_dir: str = DEFAULT_COMFY_DIR,
               timeout: float = 30.0) -> list:
    """Shut down the local ComfyUI process. An idle ComfyUI left running
    after /free still stalls the local llama-server (run 20261229_165153:
    every QA call timed out; with ComfyUI stopped the same call took ~6 s).
    The next run auto-starts it again. Returns the stopped PIDs."""
    pids = find_comfy_pids(comfy_url, comfy_dir)
    for pid in pids:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, creationflags=CREATE_NO_WINDOW)
    if pids:
        _tile_node_cache.pop(_base(comfy_url), None)
        deadline = time.time() + timeout
        while time.time() < deadline and check_comfy_health(comfy_url, timeout=1.0).get("ok"):
            time.sleep(0.5)
        time.sleep(2.0)  # let the driver release the CUDA context
    return pids


def ensure_tile_nodes(comfy_url: str = DEFAULT_COMFY_URL, comfy_dir: str = DEFAULT_COMFY_DIR,
                      log=None) -> bool:
    """Make sure the running ComfyUI has the seamless-tile nodes, restarting
    it once when an already-running instance was started without them."""
    changed = install_tile_nodes(comfy_dir)
    if not changed and tile_nodes_available(comfy_url, refresh=True):
        return True
    if not (Path(comfy_dir) / "custom_nodes" / TILE_NODE_FILE).is_file():
        return False
    if log:
        log("restarting ComfyUI to load the seamless tile nodes")
    if not stop_comfy(comfy_url, comfy_dir):
        return tile_nodes_available(comfy_url, refresh=True)
    info = ensure_comfy_running(comfy_url, comfy_dir, log=log)
    return bool(info.get("ok")) and tile_nodes_available(comfy_url, refresh=True)


# ---------------------------------------------------------------- workflow / prompt
def load_workflow(comfy_dir: str = DEFAULT_COMFY_DIR, workflow_path=None) -> dict:
    """On-disk verified workflow if readable, else the embedded template."""
    candidates = []
    if workflow_path:
        candidates.append(Path(workflow_path))
    candidates.append(Path(comfy_dir) / "workflows" / WORKFLOW_NAME)
    for p in candidates:
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict) and data:
                    return data
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
    return copy.deepcopy(WORKFLOW_TEMPLATE)


# SDXL-only boilerplate that conflicts with the FLUX.2 trigger phrasing.
# Visual detail (view, colours, pose, outline, palette) is kept.
import re

_SDXL_TAG_RES = [re.compile(p, re.I) for p in (
    r"^pixel art sprite$",
    r"^pixel art$",
    r"^pixel$",
    r"^game asset$",
    r"^transparent background$",
    r"^(?:\d+-bit\s+)?(?:snes\s+|rpg\s+)*pixel art(?:\s+game)?(?:\s+sprite)?$",
    r"^(?:on\s+)?(?:a\s+)?(?:plain\s+|flat\s+|solid\s+)?(?:bright\s+|solid\s+)*(?:mid[- ]?)?(?:grey|gray|green|white|chroma key green)\s+background$",
    r"^(?:flat\s+)?solid\s+bright\s+green\s+background$",
    r"^(?:centered|centred)\s+on\s+.*background$",
    r"^isolated sprite$",
    r"^sprite$",
    r"^on\s+(?:a\s+)?(?:plain\s+)?(?:white|grey|gray|green)\s+background$",
)]


def format_flux_prompt(sdxl_prompt, opaque: bool = False) -> str:
    """Wrap a harness/SDXL prompt in the Limbicnation trigger words:
    "pixel art sprite, <cleaned prompt>, game asset, transparent background".

    For tile/backdrop entries (opaque=True) the wrapper drops the "sprite"
    framing and the transparent-background demand:
    "pixel art, <cleaned prompt>, game asset"."""
    text = str(sdxl_prompt or "").replace("\n", " ")
    parts = [p.strip(" .;") for p in text.split(",")]
    kept = []
    for p in parts:
        if not p:
            continue
        if any(rx.match(p) for rx in _SDXL_TAG_RES):
            continue
        # strip a leading trigger if glued to the first clause
        p2 = re.sub(r"^pixel art sprite\b[,:]?\s*", "", p, flags=re.I).strip()
        if p2 and p2 not in kept:
            kept.append(p2)
    core = ", ".join(kept).strip(" ,")
    if not core:
        core = "a single game sprite"
    if opaque:
        return f"{TRIGGER_PREFIX_OPAQUE}, {core}, {TRIGGER_SUFFIX_OPAQUE}"
    return f"{TRIGGER_PREFIX}, {core}, {TRIGGER_SUFFIX}"


def build_workflow(prompt: str, seed: int, filename_prefix: str = "spritecodex_flux2",
                   width: int = 512, height: int = 512, workflow: dict | None = None,
                   comfy_dir: str = DEFAULT_COMFY_DIR) -> dict:
    """Patch prompt, seed, size and output prefix into a copy of the workflow."""
    wf = copy.deepcopy(workflow if workflow is not None else load_workflow(comfy_dir))
    text_nodes = [n for n in wf.values() if isinstance(n, dict)
                  and n.get("class_type") in ("CLIPTextEncode", "CLIPTextEncodeFlux")]
    # positive prompt: the encode node NOT feeding ConditioningZeroOut, else first
    zeroed = set()
    for n in wf.values():
        if isinstance(n, dict) and n.get("class_type") == "ConditioningZeroOut":
            c = (n.get("inputs") or {}).get("conditioning")
            if isinstance(c, list) and c:
                zeroed.add(str(c[0]))
    pos = None
    for nid, n in wf.items():
        if n in text_nodes and str(nid) not in zeroed:
            title = str((n.get("_meta") or {}).get("title") or "").lower()
            if "negative" in title:
                continue
            pos = n
            break
    if pos is None and text_nodes:
        pos = text_nodes[0]
    if pos is None:
        raise ComfyError("workflow has no CLIPTextEncode node")
    pos.setdefault("inputs", {})["text"] = prompt
    seeded = False
    for n in wf.values():
        if not isinstance(n, dict):
            continue
        ins = n.setdefault("inputs", {})
        if "noise_seed" in ins:
            ins["noise_seed"] = int(seed)
            seeded = True
        elif n.get("class_type") == "KSampler" and "seed" in ins:
            ins["seed"] = int(seed)
            seeded = True
        if n.get("class_type") == "SaveImage":
            ins["filename_prefix"] = filename_prefix
        if n.get("class_type") in ("EmptyFlux2LatentImage", "EmptySD3LatentImage", "EmptyLatentImage"):
            ins["width"] = int(width)
            ins["height"] = int(height)
        if n.get("class_type") == "Flux2Scheduler":
            ins["width"] = int(width)
            ins["height"] = int(height)
        # Pin the text encoder device even if an older on-disk workflow says "default".
        if n.get("class_type") in ("CLIPLoader", "DualCLIPLoader", "TripleCLIPLoader", "QuadrupleCLIPLoader"):
            ins["device"] = TEXT_ENCODER_DEVICE
    if not seeded:
        raise ComfyError("workflow has no seed input")
    return wf


# ---------------------------------------------------------------- generation
def submit_workflow(wf: dict, comfy_url: str = DEFAULT_COMFY_URL, timeout: float = 30.0) -> str:
    client_id = uuid.uuid4().hex
    code, raw = _post_api(_base(comfy_url), "prompt",
                          {"prompt": wf, "client_id": client_id}, timeout)
    data = json.loads(raw.decode("utf-8", "replace") or "{}")
    pid = data.get("prompt_id") if isinstance(data, dict) else None
    if not pid:
        raise ComfyError(f"ComfyUI did not return a prompt_id: {str(data)[:300]}")
    return str(pid)


def interrupt_comfy(comfy_url: str = DEFAULT_COMFY_URL, timeout: float = 10.0) -> bool:
    """Ask ComfyUI to interrupt the currently executing prompt (POST /api/interrupt)."""
    try:
        code, _ = _post_api(_base(comfy_url), "interrupt", {}, timeout)
        return 200 <= int(code) < 300
    except Exception:  # noqa: BLE001
        return False


def wait_for_images(prompt_id: str, comfy_url: str = DEFAULT_COMFY_URL,
                    timeout: float | None = None, poll_s: float = 0.4,
                    cancel_check=None) -> list:
    """Poll /api/history/<id> until outputs appear. Returns image descriptors.

    Gives up after `timeout` seconds (default 120, SPRITE_CODEX_COMFY_TIMEOUT),
    interrupts the stalled prompt, and raises ComfyError instead of hanging."""
    if timeout is None:
        timeout = default_render_timeout()
    base = _base(comfy_url)
    deadline = time.time() + float(timeout)
    while time.time() < deadline:
        if cancel_check is not None and cancel_check():
            interrupt_comfy(comfy_url)
            raise ComfyError("cancelled")
        try:
            code, hist = _get_json_api(base, "history/" + urllib.parse.quote(prompt_id), 10.0)
        except Exception:  # noqa: BLE001 - transient
            hist = None
        entry = hist.get(prompt_id) if isinstance(hist, dict) else None
        if isinstance(entry, dict):
            status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
            if str(status.get("status_str") or "").lower() == "error":
                msgs = status.get("messages")
                raise ComfyError(f"ComfyUI execution error: {str(msgs)[:400]}")
            images = []
            for out in (entry.get("outputs") or {}).values():
                if isinstance(out, dict):
                    for im in out.get("images") or []:
                        if isinstance(im, dict) and im.get("filename"):
                            images.append(im)
            if images:
                return images
            if status.get("completed") and not images:
                raise ComfyError("ComfyUI finished without an output image")
        time.sleep(poll_s)
    interrupted = interrupt_comfy(comfy_url)
    raise ComfyError(
        f"ComfyUI sprite render stalled: no image after {int(timeout)}s for prompt {prompt_id}; "
        + ("sent POST /interrupt to stop it" if interrupted else "POST /interrupt failed"))


def download_image(desc: dict, comfy_url: str = DEFAULT_COMFY_URL, timeout: float = 60.0) -> bytes:
    q = urllib.parse.urlencode({
        "filename": desc.get("filename", ""),
        "subfolder": desc.get("subfolder", "") or "",
        "type": desc.get("type", "output") or "output",
    })
    base = _base(comfy_url)
    last = None
    for prefix in ("/api/view?", "/view?"):
        try:
            code, raw = _request(base + prefix + q, timeout=timeout)
            return raw
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code != 404:
                raise
    raise ComfyError(f"could not download image {desc}") from last


# ---------------------------------------------------------------- post-processing
def _border_pixels(rgb: np.ndarray, band: int = 3) -> np.ndarray:
    h, w = rgb.shape[:2]
    b = max(1, min(band, h // 2, w // 2))
    return np.concatenate([
        rgb[:b, :, :].reshape(-1, 3), rgb[-b:, :, :].reshape(-1, 3),
        rgb[:, :b, :].reshape(-1, 3), rgb[:, -b:, :].reshape(-1, 3)])


def _dilate4(mask: np.ndarray) -> np.ndarray:
    """4-connected dilation, no wrap-around."""
    n = mask.copy()
    n[1:, :] |= mask[:-1, :]
    n[:-1, :] |= mask[1:, :]
    n[:, 1:] |= mask[:, :-1]
    n[:, :-1] |= mask[:, 1:]
    return n


def _flood_from_border(cand: np.ndarray) -> np.ndarray:
    h, w = cand.shape
    bgmask = np.zeros((h, w), dtype=bool)
    dq = deque()
    for x in range(w):
        for y in (0, h - 1):
            if cand[y, x] and not bgmask[y, x]:
                bgmask[y, x] = True
                dq.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if cand[y, x] and not bgmask[y, x]:
                bgmask[y, x] = True
                dq.append((y, x))
    while dq:
        y, x = dq.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and cand[ny, nx] and not bgmask[ny, nx]:
                bgmask[ny, nx] = True
                dq.append((ny, nx))
    return bgmask


def _label4(mask: np.ndarray):
    """4-connected components. Returns list of (ys, xs) index arrays."""
    h, w = mask.shape
    seen = np.zeros((h, w), dtype=bool)
    comps = []
    ys, xs = np.nonzero(mask)
    for y0, x0 in zip(ys.tolist(), xs.tolist()):
        if seen[y0, x0]:
            continue
        stack = [(y0, x0)]
        seen[y0, x0] = True
        cy, cx = [], []
        while stack:
            y, x = stack.pop()
            cy.append(y)
            cx.append(x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        comps.append((np.asarray(cy), np.asarray(cx)))
    return comps


def _shift_fg(lum: np.ndarray, fg: np.ndarray, dy: int, dx: int):
    """Neighbour luminance and foreground flag at offset (dy, dx), no wrap."""
    h, w = lum.shape
    sh = np.zeros_like(lum)
    sh_fg = np.zeros_like(fg)
    ys = slice(max(dy, 0), h + min(dy, 0))
    xs = slice(max(dx, 0), w + min(dx, 0))
    yd = slice(max(-dy, 0), h + min(-dy, 0))
    xd = slice(max(-dx, 0), w + min(-dx, 0))
    sh[yd, xd] = lum[ys, xs]
    sh_fg[yd, xd] = fg[ys, xs]
    return sh, sh_fg


def _checker_modes(border: np.ndarray):
    """If the border looks like a neutral light/dark checkerboard, return its
    two tile colours (dark, light); otherwise None."""
    sat = border.max(axis=1) - border.min(axis=1)
    if float((sat <= 16).mean()) < 0.8:
        return None
    lum = border @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    p20 = float(np.percentile(lum, 20))
    p80 = float(np.percentile(lum, 80))
    if p80 - p20 < 12.0:
        return None
    mid = (p20 + p80) / 2.0
    dark = border[lum <= mid]
    light = border[lum > mid]
    n = float(len(border))
    if len(dark) < 0.15 * n or len(light) < 0.15 * n:
        return None
    c_dark = np.median(dark, axis=0)
    c_light = np.median(light, axis=0)
    sep = float(np.linalg.norm(c_dark - c_light))
    if sep < 14.0 or sep > 90.0:
        return None
    for grp, c in ((dark, c_dark), (light, c_light)):
        if float(np.percentile(np.sqrt(((grp - c) ** 2).sum(axis=1)), 80)) > 12.0:
            return None
    return c_dark.astype(np.float32), c_light.astype(np.float32)


def _dist_to_segment(rgb: np.ndarray, c1: np.ndarray, c2: np.ndarray) -> np.ndarray:
    """RGB distance from each pixel to the segment between two colours."""
    v = c2 - c1
    vv = float(np.dot(v, v)) or 1.0
    t = np.clip(((rgb - c1) * v).sum(axis=2) / vv, 0.0, 1.0)
    proj = c1 + t[:, :, None] * v
    return np.sqrt(((rgb - proj) ** 2).sum(axis=2))


def remove_background_flood(img: Image.Image, tol: float = 42.0,
                            soft: float = 18.0) -> Image.Image:
    """Background removal for flat sprite backdrops.

    1. Exterior: flood-fill from the border through pixels close to the
       median border colour. The tolerance is adaptive and tighter than the
       legacy `tol`, so thin bright details (white filaments, drips) that are
       distinct from a beige or grey backdrop are not eaten.
    2. Enclosed holes: interior connected regions that closely match the
       backdrop (tighter tolerance, similar chroma, flat colour, minimum
       area) are removed even when the border flood cannot reach them, e.g.
       background trapped inside coils or between limbs. Skipped when the
       backdrop itself is near-white, because enclosed white sprite parts
       (skulls, eyes) cannot be told apart from a white hole.
    Checkerboard backdrops (two neutral tile colours on the border) are
       detected first: the exterior flood then treats both tile colours and
       the blend between them as background, and enclosed pockets that
       contain the darker tile colour are removed.
    3. Defringe: light anti-aliased halo pixels touching transparency that
       sit against a darker outline are dropped, unless they border a
       brighter detail (the edge of a white filament). Alpha is hard
       (0 or 255) so 64x64 snaps have no grey halo.
    `tol` and `soft` keep their old meaning as upper bounds.
    """
    rgba = np.asarray(img.convert("RGBA")).copy()
    rgb = rgba[:, :, :3].astype(np.float32)
    h, w = rgb.shape[:2]
    border = _border_pixels(rgb).astype(np.float32)
    bg = np.median(border, axis=0)
    bdist = np.sqrt(((border - bg) ** 2).sum(axis=1))
    p95 = float(np.percentile(bdist, 95))
    dist = np.sqrt(((rgb - bg) ** 2).sum(axis=2))

    ext_tol = float(np.clip(p95 * 2.0 + 6.0, 10.0, min(float(tol), 24.0)))
    hole_tol = float(min(float(tol) * 0.65, max(16.0, p95 * 2.0 + 10.0)))

    checker = _checker_modes(border)
    if checker is not None:
        # Checkerboard backdrop: both tile colours (and the anti-aliased
        # blend between them) count as background for the exterior flood.
        seg = _dist_to_segment(rgb, checker[0], checker[1])
        # Darker tile edges / soft contact shading sit a little below the
        # darker tile colour; include neutral pixels just darker than it.
        axis = checker[1] - checker[0]
        axis = axis / (float(np.linalg.norm(axis)) or 1.0)
        along = ((rgb - checker[0]) * axis).sum(axis=2)
        perp = np.sqrt(np.maximum(((rgb - checker[0]) ** 2).sum(axis=2) - along ** 2, 0.0))
        darker_bg = (along < 0) & (along >= -20.0) & (perp <= 10.0)
        cand = (seg <= 14.0) | darker_bg | (rgba[:, :, 3] < 128)
    else:
        cand = (dist <= ext_tol) | (rgba[:, :, 3] < 128)
    bgmask = _flood_from_border(cand)

    lum = rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    chroma = rgb - lum[:, :, None]
    bg_lum = float(bg @ np.array([0.299, 0.587, 0.114], dtype=np.float32))
    bg_ch = bg - bg_lum
    cdist = np.sqrt(((chroma - bg_ch) ** 2).sum(axis=2))
    near_white_bg = bool(bg.min() >= 232 and (bg.max() - bg.min()) <= 12)

    holes = np.zeros((h, w), dtype=bool)
    sat_all = rgb.max(axis=2) - rgb.min(axis=2)
    scale = (h * w) / float(512 * 512)
    min_area = max(6, int(round(12 * scale)))
    if checker is not None:
        # Enclosed checkerboard pockets: regions matching either tile colour.
        # Only pockets that contain the darker tile are removed, so an
        # enclosed pure-white highlight is kept.
        hole_cand = ((~bgmask) & (rgba[:, :, 3] >= 128) & (seg <= 12.0)
                     & (sat_all <= 16.0))
        dark_tile = np.sqrt(((rgb - checker[0]) ** 2).sum(axis=2)) <= 12.0
        for ys, xs in _label4(hole_cand):
            if len(ys) < min_area:
                continue
            if not dark_tile[ys, xs].any():
                continue
            holes[ys, xs] = True
    elif not near_white_bg:
        hole_cand = ((~bgmask) & (rgba[:, :, 3] >= 128)
                     & (dist <= hole_tol) & (cdist <= 6.0))
        for ys, xs in _label4(hole_cand):
            if len(ys) < min_area:
                continue
            if float(rgb[ys, xs].std(axis=0).mean()) > 16.0:
                continue
            holes[ys, xs] = True
    removed = bgmask | holes

    limit = float(tol) + float(soft)
    sat = rgb.max(axis=2) - rgb.min(axis=2)
    offsets = [(dy, dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]
    for _ in range(2):
        near = _dilate4(removed) & ~removed
        blendish = (cdist <= 10.0) | (sat <= 28)
        darker = np.zeros_like(removed)
        brighter = np.zeros_like(removed)
        fg = ~removed
        for dy, dx in offsets:
            sh, sh_fg = _shift_fg(lum, fg, dy, dx)
            darker |= sh_fg & (sh < lum - 28)
            brighter |= sh_fg & (sh > lum + 18) & (sh > bg_lum + 12)
        drop = near & (dist < limit) & blendish & darker & ~brighter
        if not drop.any():
            break
        removed |= drop

    alpha = np.where(removed, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = np.minimum(rgba[:, :, 3], alpha)
    return Image.fromarray(rgba, "RGBA")


def crop_and_fit(img: Image.Image, size: tuple[int, int], margin: int = 1) -> Image.Image:
    """Same as bake_art.crop_and_fit: tight crop (+margin), pad transparently
    to the target aspect ratio, subject centred with breathing room."""
    a = np.asarray(img)[:, :, 3]
    ys, xs = np.where(a >= 128)
    if len(xs) == 0:
        return img
    x0, x1 = max(xs.min() - margin, 0), min(xs.max() + 1 + margin, img.width)
    y0, y1 = max(ys.min() - margin, 0), min(ys.max() + 1 + margin, img.height)
    crop = img.crop((int(x0), int(y0), int(x1), int(y1)))
    tw, th = size
    cw, ch = crop.size
    target_ratio = tw / th
    if cw / ch > target_ratio:
        nw, nh = cw, int(round(cw / target_ratio))
    else:
        nw, nh = int(round(ch * target_ratio)), ch
    pad = max(2, int(round(max(nw, nh) * 0.04)))
    nw, nh = nw + 2 * pad, nh + 2 * pad
    canvas = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
    canvas.paste(crop, ((nw - cw) // 2, (nh - ch) // 2))
    return canvas


def snap_to_grid(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Same as bake_art.snap_to_grid: per-cell modal colour over opaque
    pixels, binary alpha (cell opaque when >= 50% of its pixels are)."""
    src = np.asarray(img.convert("RGBA"))
    H, W = src.shape[:2]
    tw, th = size
    out = np.zeros((th, tw, 4), dtype=np.uint8)
    ys = np.linspace(0, H, th + 1).round().astype(int)
    xs = np.linspace(0, W, tw + 1).round().astype(int)
    for j in range(th):
        y0, y1 = ys[j], max(ys[j + 1], ys[j] + 1)
        for i in range(tw):
            x0, x1 = xs[i], max(xs[i + 1], xs[i] + 1)
            cell = src[y0:y1, x0:x1].reshape(-1, 4)
            opaque = cell[:, 3] >= 128
            if opaque.mean() < 0.5:
                continue
            px = cell[opaque][:, :3]
            q = (px >> 3).astype(np.int32)
            keys = (q[:, 0] << 10) | (q[:, 1] << 5) | q[:, 2]
            vals, counts = np.unique(keys, return_counts=True)
            best = vals[counts.argmax()]
            members = px[keys == best]
            colour = np.median(members, axis=0).round().astype(np.uint8)
            out[j, i, :3] = colour
            out[j, i, 3] = 255
    return Image.fromarray(out, "RGBA")


BANDS = np.array([0, 64, 128, 192, 255], dtype=np.int16)


def to_banded_gray(img: Image.Image) -> Image.Image:
    """Same as bake_art.to_banded_gray (5 luminance-rank bands)."""
    arr = np.asarray(img.convert("RGBA")).copy()
    opaque = arr[:, :, 3] >= 128
    if not opaque.any():
        return Image.fromarray(arr, "RGBA")
    rgb = arr[:, :, :3].astype(np.float32)
    lum = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    vals = lum[opaque]
    cuts = np.quantile(vals, [0.15, 0.40, 0.75, 0.92])
    idx = np.digitize(lum, cuts, right=False)
    gray = BANDS[np.clip(idx, 0, 4)].astype(np.uint8)
    for c in range(3):
        arr[:, :, c] = np.where(opaque, gray, 0)
    arr[:, :, 3] = np.where(opaque, 255, 0)
    return Image.fromarray(arr, "RGBA")


def postprocess_sprite(raw: Image.Image, size=(64, 64), tol: float = 42.0):
    """raw -> (cutout RGBA, snapped size RGBA, banded size RGBA)."""
    size = (int(size[0]), int(size[1]))
    cut = remove_background_flood(raw, tol=tol)
    snapped = snap_to_grid(crop_and_fit(cut, size), size)
    return cut, snapped, to_banded_gray(snapped)


def postprocess_tile(raw: Image.Image, size=(64, 64)):
    """opaque_full_bleed_tile: keep the whole raw frame, no background
    removal, no crop, no padding. Downscale the full square to `size` with
    nearest-neighbour and return a fully opaque RGBA image. Nearest
    sampling reads each output pixel from inside its own source cell, so a
    wrap-around source keeps its wrap."""
    size = (int(size[0]), int(size[1]))
    small = raw.convert("RGB").resize(size, Image.Resampling.NEAREST)
    return small.convert("RGBA")


def postprocess_backdrop(raw: Image.Image, size=(256, 144)):
    """opaque_full_frame: FLUX renders backdrops natively at the target
    aspect (backdrop_render_size), so the whole frame is simply downscaled.
    Only a mismatched source (e.g. a square SDXL frame) is centre-cropped to
    the target aspect ratio. Downscale to `size` with nearest-neighbour.
    Returns (fully opaque RGBA image, crop meta dict) where the meta records
    the source crop box [x0, y0, x1, y1] and the source size."""
    size = (int(size[0]), int(size[1]))
    im = raw.convert("RGB")
    w, h = im.size
    target_ratio = size[0] / size[1]
    src_ratio = w / h
    if abs(src_ratio - target_ratio) / target_ratio < 0.02:
        box = (0, 0, w, h)
    elif src_ratio > target_ratio:
        # too wide: crop equally from left and right
        cw = int(round(h * target_ratio))
        x0 = (w - cw) // 2
        box = (x0, 0, x0 + cw, h)
    elif src_ratio < target_ratio:
        # too tall (a square source is): remove equal strips top and bottom
        ch = int(round(w / target_ratio))
        y0 = (h - ch) // 2
        box = (0, y0, w, y0 + ch)
    else:
        box = (0, 0, w, h)
    cropped = im.crop(box)
    small = cropped.resize(size, Image.Resampling.NEAREST)
    meta = {"box": [int(box[0]), int(box[1]), int(box[2]), int(box[3])],
            "source": [int(w), int(h)], "mode": RENDER_MODE_FRAME}
    return small.convert("RGBA"), meta


def _sibling(output_path: Path, kind: str) -> Path | None:
    """.../snapped/<cat>/<file>.png -> .../<kind>/<cat>/<file>.png"""
    parts = list(output_path.parts)
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] == "snapped":
            parts[i] = kind
            return Path(*parts)
    return None


def render_sprite_comfy(prompt, seed, output_path, raw_path=None,
                       comfy_url: str = DEFAULT_COMFY_URL, size=(64, 64),
                       timeout: float | None = None, comfy_dir: str = DEFAULT_COMFY_DIR,
                       workflow: dict | None = None, cancel_check=None,
                       format_prompt: bool = True, tol: float = 42.0,
                       render_mode: str | None = None) -> dict:
    """Render one sprite with FLUX.2 klein 4B via ComfyUI and write the
    bake_art-style outputs. `output_path` is the snapped PNG
    (.../snapped/<category>/<id>_v<k>.png); cutout/ and banded/ siblings are
    written next to it, and the raw 512x512 PNG goes to raw_path (or the
    raw/ sibling). Returns metadata dict.

    render_mode: per-entry render mode (SH3). For opaque_full_bleed_tile /
    opaque_full_frame entries the raw frame is kept as-is, the prompt wrapper
    drops the transparent-background demand, and the snapped output is a
    fully opaque image (tile downscale or centre-cropped backdrop) - no
    background removal, no crop_and_fit, no snap, no cutout/banded siblings."""
    output_path = Path(output_path)
    tile = is_tile_render_mode(render_mode)
    flux_prompt = (format_flux_prompt(prompt, opaque=tile)
                   if format_prompt else str(prompt))
    prefix = "spritecodex/" + output_path.stem
    mode = str(render_mode).strip().lower() if tile else None
    rw, rh = backdrop_render_size(size) if mode == RENDER_MODE_FRAME else (512, 512)
    wf = build_workflow(flux_prompt, int(seed), filename_prefix=prefix,
                        width=rw, height=rh, workflow=workflow, comfy_dir=comfy_dir)
    seamless = False
    if mode == RENDER_MODE_TILE and tile_nodes_available(comfy_url):
        make_seamless_workflow(wf, int(seed))
        seamless = True
    t0 = time.time()
    pid = submit_workflow(wf, comfy_url)
    images = wait_for_images(pid, comfy_url, timeout=timeout, cancel_check=cancel_check)
    data = download_image(images[0], comfy_url)
    raw = Image.open(io.BytesIO(data))
    raw.load()
    raw = raw.convert("RGB")

    if raw_path is None:
        raw_path = _sibling(output_path, "raw")
    if raw_path is not None:
        raw_path = Path(raw_path)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw.save(raw_path)
    crop_meta = None
    if tile:
        if str(render_mode).strip().lower() == RENDER_MODE_TILE:
            snapped = postprocess_tile(raw, size=size)
        else:
            snapped, crop_meta = postprocess_backdrop(raw, size=size)
    else:
        cut, snapped, banded = postprocess_sprite(raw, size=size, tol=tol)
    if not tile:
        cut_path = _sibling(output_path, "cutout")
        band_path = _sibling(output_path, "banded")
        if cut_path is not None:
            cut_path.parent.mkdir(parents=True, exist_ok=True)
            cut.save(cut_path)
        if band_path is not None:
            band_path.parent.mkdir(parents=True, exist_ok=True)
            banded.save(band_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    snapped.save(output_path)
    opaque = int((np.asarray(snapped)[:, :, 3] > 0).sum())
    return {
        "prompt_id": pid,
        "prompt": flux_prompt,
        "seed": int(seed),
        "output": str(output_path),
        "raw": str(raw_path) if raw_path is not None else None,
        "opaque_pixels": opaque,
        "seconds": round(time.time() - t0, 2),
        "size": [int(size[0]), int(size[1])],
        "render_mode": str(render_mode).strip().lower() if tile else None,
        "crop": crop_meta,
        "seamless": seamless,
    }
