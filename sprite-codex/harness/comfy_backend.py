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


def format_flux_prompt(sdxl_prompt) -> str:
    """Wrap a harness/SDXL prompt in the Limbicnation trigger words:
    "pixel art sprite, <cleaned prompt>, game asset, transparent background"."""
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


def remove_background_flood(img: Image.Image, tol: float = 42.0,
                            soft: float = 18.0) -> Image.Image:
    """Border flood-fill background removal.

    The background colour is the median of the outer border. Pixels within
    `tol` (RGB euclidean distance) of it AND connected to the border through
    other such pixels become transparent. Interior light pixels enclosed by
    the sprite (skulls, eyes, highlights) are never reached, so they stay.
    A soft band (tol .. tol+soft) on the cut edge gets partial alpha to avoid
    a hard halo; alpha is then cleaned (tiny specks dropped)."""
    rgba = np.asarray(img.convert("RGBA")).copy()
    rgb = rgba[:, :, :3].astype(np.float32)
    h, w = rgb.shape[:2]
    border = _border_pixels(rgb).astype(np.float32)
    bg = np.median(border, axis=0)
    dist = np.sqrt(((rgb - bg) ** 2).sum(axis=2))
    cand = dist <= float(tol)
    # already-transparent input stays background
    cand |= rgba[:, :, 3] < 128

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

    alpha = np.where(bgmask, 0, 255).astype(np.uint8)
    # soft edge: foreground pixels touching the removed background whose colour
    # is close to the background fade proportionally (anti-aliased fringe).
    if soft > 0:
        near = np.zeros_like(bgmask)
        near[1:, :] |= bgmask[:-1, :]
        near[:-1, :] |= bgmask[1:, :]
        near[:, 1:] |= bgmask[:, :-1]
        near[:, :-1] |= bgmask[:, 1:]
        fringe = near & ~bgmask & (dist < float(tol) + float(soft))
        if fringe.any():
            frac = (dist[fringe] - float(tol)) / float(soft)
            alpha[fringe] = np.clip(frac * 255.0, 0, 255).astype(np.uint8)
    # alpha cleanup: drop nearly invisible fringe pixels
    alpha[alpha < 24] = 0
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
                       format_prompt: bool = True, tol: float = 42.0) -> dict:
    """Render one sprite with FLUX.2 klein 4B via ComfyUI and write the
    bake_art-style outputs. `output_path` is the snapped PNG
    (.../snapped/<category>/<id>_v<k>.png); cutout/ and banded/ siblings are
    written next to it, and the raw 512x512 PNG goes to raw_path (or the
    raw/ sibling). Returns metadata dict."""
    output_path = Path(output_path)
    flux_prompt = format_flux_prompt(prompt) if format_prompt else str(prompt)
    prefix = "spritecodex/" + output_path.stem
    wf = build_workflow(flux_prompt, int(seed), filename_prefix=prefix,
                        workflow=workflow, comfy_dir=comfy_dir)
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
    cut, snapped, banded = postprocess_sprite(raw, size=size, tol=tol)
    cut_path = _sibling(output_path, "cutout")
    band_path = _sibling(output_path, "banded")
    if cut_path is not None:
        cut_path.parent.mkdir(parents=True, exist_ok=True)
        cut.save(cut_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    snapped.save(output_path)
    if band_path is not None:
        band_path.parent.mkdir(parents=True, exist_ok=True)
        banded.save(band_path)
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
    }
