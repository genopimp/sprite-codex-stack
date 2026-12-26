#!/usr/bin/env python
r"""bake_art.py - local SDXL + pixel-art-xl LoRA batch sprite baker.

Reads a JSON manifest of part descriptions, generates N seeded variants per
item with SDXL fp16 + madebyollin/sdxl-vae-fp16-fix + nerijs/pixel-art-xl,
then post-processes each image (pure numpy + Pillow, deterministic):

  1. border flood-fill background removal (corner-sampled colour + chroma key)
  2. tight alpha crop with 1px margin, centred into the target [w, h] aspect
  3. pixel-grid snapping: per-cell modal colour, binary alpha -> crisp pixels
  4. 5-band grayscale version (Sprite-engine imported-art remap convention)

Outputs under --out (default D:\LLM\art-gen\output):
  raw/<category>/<id>_v<k>.png        1024x1024 generation
  cutout/<category>/<id>_v<k>.png     background removed, full res
  snapped/<category>/<id>_v<k>.png    target-size colour pixel art
  banded/<category>/<id>_v<k>.png     target-size 5-band gray (0/64/128/192/255)
  contact_sheets/<category>[_N].png   4x labelled sheets
  index.json                         what was produced

--dry-run validates everything without touching the GPU.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

os.environ.setdefault("HF_HOME", r"D:\LLM\art-gen\hf-cache")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(r"D:\LLM\art-gen")
DEFAULT_MANIFEST = ROOT / "manifest.json"
DEFAULT_OUT = ROOT / "output"
SPRITE_ENGINE = Path(r"C:\Users\edwar\development\Sprite-engine")

SDXL_REPO = "stabilityai/stable-diffusion-xl-base-1.0"
VAE_REPO = "madebyollin/sdxl-vae-fp16-fix"
LORA_REPO = "nerijs/pixel-art-xl"
LORA_FILE = "pixel-art-xl.safetensors"

GEN_SIZE = 1024
BANDS = np.array([0, 64, 128, 192, 255], dtype=np.int16)

# Sprite-engine parts/<category>/ vocabulary (png_template.PART_CATEGORIES).
PART_CATEGORIES = ("body", "armor", "helm", "regalia", "cloak", "weapon", "shield", "growth", "effect", "class", "item")

DEFAULT_STYLE = (
    "pixel, 16-bit RPG pixel art game sprite, {view}, single isolated {subject} centered, "
    "filling most of the frame, crisp dark outline, limited palette, flat solid bright green "
    "background, no text, no shadow on the ground"
)
DEFAULT_NEGATIVE = (
    "blurry, anti-aliased, smooth gradients, soft edges, jpeg artifacts, 3d render, realistic, "
    "photo, painterly, text, watermark, signature, frame, border, drop shadow, cast shadow, "
    "scenery, background clutter, multiple objects, cropped, out of frame"
)
VIEW_BY_CATEGORY = {
    "body": "top-down three-quarter view front-facing character",
    "effect": "front view",
}


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- manifest
def parse_hex(s: str) -> tuple[int, int, int]:
    s = str(s).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        raise ValueError(f"bad colour {s!r}; expected #rrggbb")
    return tuple(int(s[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def load_manifest(path: Path) -> tuple[dict, list[str]]:
    errors: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return {}, [f"cannot read manifest {path}: {exc}"]
    if not isinstance(data, dict):
        return {}, ["manifest root must be a JSON object"]
    m = {
        "style": data.get("style", DEFAULT_STYLE),
        "negative_prompt": data.get("negative_prompt", DEFAULT_NEGATIVE),
        "variants": data.get("variants", 4),
        "base_seed": data.get("base_seed", 1000),
        "bg_color": data.get("bg_color", "#00ff00"),
        "items": data.get("items", []),
    }
    for key in ("style", "negative_prompt"):
        if not isinstance(m[key], str):
            errors.append(f"{key} must be a string")
    for key in ("variants", "base_seed"):
        if not isinstance(m[key], int) or isinstance(m[key], bool) or m[key] < (1 if key == "variants" else 0):
            errors.append(f"{key} must be a positive integer")
    try:
        parse_hex(m["bg_color"])
    except ValueError as exc:
        errors.append(str(exc))
    if not isinstance(m["items"], list) or not m["items"]:
        errors.append("items must be a non-empty list")
        m["items"] = []
    seen: set[str] = set()
    items = []
    for n, it in enumerate(m["items"]):
        where = f"items[{n}]"
        if not isinstance(it, dict):
            errors.append(f"{where} must be an object")
            continue
        iid = it.get("id")
        if not isinstance(iid, str) or not re.fullmatch(r"[A-Za-z0-9_\-]+", iid or ""):
            errors.append(f"{where}: id must be a filename-safe string [A-Za-z0-9_-]")
            continue
        where = f"items[{n}] ({iid})"
        if iid in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(iid)
        cat = it.get("category")
        if cat not in PART_CATEGORIES:
            errors.append(f"{where}: category {cat!r} not in {list(PART_CATEGORIES)}")
        size = it.get("size")
        if not (isinstance(size, list) and len(size) == 2 and all(isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 256 for v in size)):
            errors.append(f"{where}: size must be [w, h] ints in 1..256")
        if not isinstance(it.get("desc"), str) or not it.get("desc", "").strip():
            errors.append(f"{where}: desc must be a non-empty string")
        strength = it.get("strength", 0.55)
        if not isinstance(strength, (int, float)) or not 0 < float(strength) <= 1:
            errors.append(f"{where}: strength must be in (0, 1]")
        guide = it.get("guide_png")
        if guide is not None:
            gp = Path(guide)
            if not gp.is_absolute():
                gp = (path.parent / gp) if not (SPRITE_ENGINE / gp).exists() else (SPRITE_ENGINE / gp)
            if not gp.exists():
                errors.append(f"{where}: guide_png not found: {guide}")
            guide = str(gp)
        items.append({
            "id": iid,
            "category": cat,
            "slot": it.get("slot"),
            "item_class": it.get("item_class"),
            "size": size,
            "desc": it.get("desc", ""),
            "view": it.get("view"),
            "guide_png": guide,
            "strength": float(strength) if isinstance(strength, (int, float)) else 0.55,
            "variants": it.get("variants"),
            "seed": it.get("seed"),
        })
    m["items"] = items
    return m, errors


def build_prompt(m: dict, it: dict) -> str:
    style = m["style"]
    view = it.get("view") or VIEW_BY_CATEGORY.get(it["category"], "front view")
    subject = "character" if it["category"] == "body" else "object"
    try:
        style = style.format(view=view, subject=subject)
    except (KeyError, IndexError, ValueError):
        pass
    prompt = f"{it['desc'].strip()}, {style}"
    if not re.search(r"\bpixel\b", prompt, re.I):
        prompt = "pixel, " + prompt
    return prompt


# ---------------------------------------------------------------- caches / guards
def cached_snapshot(repo: str) -> Path | None:
    """Snapshot dir of a cached repo. Looked up on disk directly because
    snapshot_download(local_files_only=True) raises IncompleteSnapshotError for
    intentionally partial downloads (we skipped the full-precision weights)."""
    hub = Path(os.environ["HF_HOME"]) / "hub" / ("models--" + repo.replace("/", "--"))
    snaps = hub / "snapshots"
    if not snaps.is_dir():
        return None
    ref = hub / "refs" / "main"
    if ref.exists():
        cand = snaps / ref.read_text().strip()
        if cand.is_dir():
            return cand
    dirs = sorted((d for d in snaps.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
    return dirs[-1] if dirs else None


def cache_report() -> list[str]:
    problems = []
    checks = {
        SDXL_REPO: [
            "model_index.json", "scheduler/scheduler_config.json",
            "text_encoder/config.json", "text_encoder/model.fp16.safetensors",
            "text_encoder_2/config.json", "text_encoder_2/model.fp16.safetensors",
            "tokenizer/vocab.json", "tokenizer_2/vocab.json",
            "unet/config.json", "unet/diffusion_pytorch_model.fp16.safetensors",
        ],
        VAE_REPO: ["config.json", "diffusion_pytorch_model.safetensors"],
        LORA_REPO: [LORA_FILE],
    }
    for repo, need in checks.items():
        snap = cached_snapshot(repo)
        if snap is None:
            problems.append(f"{repo}: not in cache")
            continue
        for rel in need:
            f = snap / rel
            if not f.exists() or f.stat().st_size == 0:
                problems.append(f"{repo}: missing {rel}")
    return problems


def llama_server_running() -> list[int]:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq llama-server.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:  # noqa: BLE001
        return []
    pids = []
    for line in out.splitlines():
        cols = [c.strip('" ') for c in line.split('","')]
        if len(cols) >= 2 and cols[0].lower() == "llama-server.exe":
            try:
                pids.append(int(cols[1]))
            except ValueError:
                pass
    return pids


# ---------------------------------------------------------------- post-processing
_REMBG_SESSION = None

def remove_background(img: Image.Image, bg: tuple[int, int, int], tol: float = 70.0) -> Image.Image:
    """Neural foreground cutout via rembg (u2net) with hard alpha threshold for crisp pixel art."""
    global _REMBG_SESSION
    os.environ.setdefault("U2NET_HOME", str(Path(__file__).resolve().parent / "u2net-cache"))
    from rembg import new_session, remove
    if _REMBG_SESSION is None:
        _REMBG_SESSION = new_session("u2net")
    rgba = remove(img.convert("RGBA"), session=_REMBG_SESSION)
    arr = np.array(rgba)
    # Hard alpha cutoff at 128 to avoid blurry semi-transparent fringes on pixel art
    arr[:, :, 3] = np.where(arr[:, :, 3] >= 128, 255, 0).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")

def crop_and_fit(img: Image.Image, size: tuple[int, int], margin: int = 1) -> Image.Image:
    """Tight crop (+margin), then pad transparently so the canvas matches the
    target aspect ratio, keeping the subject centred."""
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
    # keep some breathing room so the outline is not flush with the edge
    pad = max(2, int(round(max(nw, nh) * 0.04)))
    nw, nh = nw + 2 * pad, nh + 2 * pad
    canvas = Image.new("RGBA", (nw, nh), (0, 0, 0, 0))
    canvas.paste(crop, ((nw - cw) // 2, (nh - ch) // 2))
    return canvas


def snap_to_grid(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Downsample to size with per-cell modal colour over opaque pixels and a
    binary alpha (cell opaque when >= 50% of its source pixels are opaque)."""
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
            # quantise slightly (5 bits/channel) so near-identical shades vote together
            q = (px >> 3).astype(np.int32)
            keys = (q[:, 0] << 10) | (q[:, 1] << 5) | q[:, 2]
            vals, counts = np.unique(keys, return_counts=True)
            best = vals[counts.argmax()]
            members = px[keys == best]
            colour = np.median(members, axis=0).round().astype(np.uint8)
            out[j, i, :3] = colour
            out[j, i, 3] = 255
    return Image.fromarray(out, "RGBA")


def to_banded_gray(img: Image.Image) -> Image.Image:
    """Map opaque pixels to Sprite-engine's 5 gray bands by luminance rank:
    darkest ~15% -> outline(0), then shadow(64), midtone(128), highlight(192),
    brightest ~10% -> accent(255). Rank-based so dark-coloured art still keeps
    internal shading instead of collapsing into the outline band."""
    arr = np.asarray(img.convert("RGBA")).copy()
    opaque = arr[:, :, 3] >= 128
    if not opaque.any():
        return Image.fromarray(arr, "RGBA")
    rgb = arr[:, :, :3].astype(np.float32)
    lum = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    vals = lum[opaque]
    # very dark pixels touching transparency are treated as the outline
    cuts = np.quantile(vals, [0.15, 0.40, 0.75, 0.92])
    idx = np.digitize(lum, cuts, right=False)
    gray = BANDS[np.clip(idx, 0, 4)].astype(np.uint8)
    for c in range(3):
        arr[:, :, c] = np.where(opaque, gray, 0)
    arr[:, :, 3] = np.where(opaque, 255, 0)
    return Image.fromarray(arr, "RGBA")


def _font(px: int):
    for name in ("consola.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default()


def build_contact_sheets(out: Path, by_cat: dict[str, list[dict]], variants: int, per_sheet: int = 20, scale: int = 4) -> list[Path]:
    sheets: list[Path] = []
    sdir = out / "contact_sheets"
    sdir.mkdir(parents=True, exist_ok=True)
    font = _font(14)
    small = _font(12)
    label_w = 190
    gap = 8
    for cat, rows in sorted(by_cat.items()):
        rows = list(rows)  # preserve manifest order (archetype, then low/mid/high/s_tier)
        for page in range(0, max(1, (len(rows) + per_sheet - 1) // per_sheet)):
            chunk = rows[page * per_sheet : (page + 1) * per_sheet]
            if not chunk:
                continue
            cell_w = max(r["size"][0] for r in chunk) * scale
            cell_h = max(r["size"][1] for r in chunk) * scale
            cols = variants * 2  # colour + banded per variant
            W = label_w + cols * (cell_w + gap) + gap
            head = 26
            row_h = cell_h + 20 + gap
            H = head + len(chunk) * row_h + gap
            sheet = Image.new("RGBA", (W, H), (40, 40, 46, 255))
            d = ImageDraw.Draw(sheet)
            for v in range(variants):
                x = label_w + (2 * v) * (cell_w + gap)
                d.text((x + 2, 6), f"v{v} colour", fill=(230, 230, 230, 255), font=small)
                d.text((x + cell_w + gap + 2, 6), f"v{v} banded", fill=(180, 180, 190, 255), font=small)
            for r_i, r in enumerate(chunk):
                y = head + r_i * row_h
                d.text((6, y + 4), r["id"], fill=(255, 255, 255, 255), font=font)
                d.text((6, y + 22), f"{r['size'][0]}x{r['size'][1]}", fill=(170, 170, 180, 255), font=small)
                for v in range(variants):
                    for kind_i, kind in enumerate(("snapped", "banded")):
                        p = out / kind / cat / f"{r['id']}_v{v}.png"
                        x = label_w + (2 * v + kind_i) * (cell_w + gap)
                        # checker background
                        for cy in range(0, cell_h, 8):
                            for cx in range(0, cell_w, 8):
                                col = (90, 90, 98, 255) if ((cx // 8 + cy // 8) % 2 == 0) else (70, 70, 78, 255)
                                d.rectangle((x + cx, y + cy, x + min(cx + 8, cell_w) - 1, y + min(cy + 8, cell_h) - 1), fill=col)
                        if p.exists():
                            im = Image.open(p).convert("RGBA")
                            im = im.resize((im.width * scale, im.height * scale), Image.Resampling.NEAREST)
                            sheet.alpha_composite(im, (x + (cell_w - im.width) // 2, y + (cell_h - im.height) // 2))
                        else:
                            d.text((x + 4, y + 4), "missing", fill=(255, 120, 120, 255), font=small)
            name = f"{cat}.png" if page == 0 else f"{cat}_{page + 1}.png"
            sheet.convert("RGB").save(sdir / name)
            sheets.append(sdir / name)
    return sheets


# ---------------------------------------------------------------- generation
class Generator:
    def __init__(self, steps: int, guidance: float, lora_scale: float):
        import torch
        from diffusers import AutoencoderKL, AutoPipelineForImage2Image, DiffusionPipeline

        self.torch = torch
        self.steps = steps
        self.guidance = guidance
        vae = AutoencoderKL.from_pretrained(VAE_REPO, torch_dtype=torch.float16)
        self.txt2img = DiffusionPipeline.from_pretrained(
            SDXL_REPO, vae=vae, variant="fp16", use_safetensors=True, torch_dtype=torch.float16
        )
        lora_path = cached_snapshot(LORA_REPO) / LORA_FILE
        self.txt2img.load_lora_weights(str(lora_path), adapter_name="pixel")
        self.txt2img.set_adapters(["pixel"], adapter_weights=[lora_scale])
        self.txt2img.enable_model_cpu_offload()
        self.txt2img.vae.enable_slicing()
        self.txt2img.vae.enable_tiling()
        self.txt2img.set_progress_bar_config(disable=True)
        self._i2i = None
        self._i2i_cls = AutoPipelineForImage2Image

    def img2img(self):
        if self._i2i is None:
            self._i2i = self._i2i_cls.from_pipe(self.txt2img)
            self._i2i.set_progress_bar_config(disable=True)
        return self._i2i

    def generate(self, prompt: str, negative: str, seed: int, guide: str | None, strength: float) -> Image.Image:
        gen = self.torch.Generator(device="cpu").manual_seed(seed)
        if guide:
            g = Image.open(guide).convert("RGBA")
            # composite guide over the chroma background, upscale nearest to GEN_SIZE
            bgc = Image.new("RGBA", g.size, (0, 255, 0, 255))
            bgc.alpha_composite(g)
            side = max(g.size)
            sq = Image.new("RGBA", (side, side), (0, 255, 0, 255))
            sq.paste(bgc, ((side - g.width) // 2, (side - g.height) // 2))
            init = sq.convert("RGB").resize((GEN_SIZE, GEN_SIZE), Image.Resampling.NEAREST)
            return self.img2img()(
                prompt=prompt, negative_prompt=negative, image=init, strength=strength,
                num_inference_steps=self.steps, guidance_scale=self.guidance, generator=gen,
            ).images[0]
        return self.txt2img(
            prompt=prompt, negative_prompt=negative, width=GEN_SIZE, height=GEN_SIZE,
            num_inference_steps=self.steps, guidance_scale=self.guidance, generator=gen,
        ).images[0]


# ---------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Batch-bake pixel-art parts with SDXL + pixel-art-xl.")
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume", action=argparse.BooleanOptionalAction, default=True,
                    help="skip variants whose snapped PNG already exists (default true)")
    ap.add_argument("--only", default="", help="comma-separated item ids")
    ap.add_argument("--variants", type=int, default=None)
    ap.add_argument("--steps", type=int, default=28)
    ap.add_argument("--guidance", type=float, default=7.5)
    ap.add_argument("--lora-scale", type=float, default=1.2)
    ap.add_argument("--force", action="store_true", help="run even if llama-server.exe is running")
    ap.add_argument("--sheets-only", action="store_true", help="only rebuild contact sheets from existing outputs")
    args = ap.parse_args(argv)

    manifest_path = args.manifest
    if not manifest_path.exists() and manifest_path == DEFAULT_MANIFEST and (ROOT / "manifest.sample.json").exists():
        log(f"{manifest_path} not found; falling back to manifest.sample.json for this run")
        manifest_path = ROOT / "manifest.sample.json"
    m, errors = load_manifest(manifest_path)
    if errors:
        log("MANIFEST ERRORS:")
        for e in errors:
            log("  - " + e)
        return 2

    variants = args.variants or m["variants"]
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    items = [it for it in m["items"] if not only or it["id"] in only]
    missing = only - {it["id"] for it in m["items"]}
    if missing:
        log(f"--only ids not in manifest: {sorted(missing)}")
        return 2
    bg = parse_hex(m["bg_color"])

    cache_problems = cache_report()
    llama = llama_server_running()

    jobs = []
    for idx, it in enumerate(m["items"]):
        if only and it["id"] not in only:
            continue
        n_var = it["variants"] or variants
        base = it["seed"] if it["seed"] is not None else m["base_seed"] + idx * 100
        for k in range(n_var):
            jobs.append((it, k, base + k))

    log(f"manifest: {manifest_path}  items: {len(items)}  variants: {variants}  jobs: {len(jobs)}")
    log(f"model cache: {'OK' if not cache_problems else 'PROBLEMS'}")
    for p in cache_problems:
        log("  - " + p)
    log(f"llama-server.exe: {'running PID ' + ','.join(map(str, llama)) if llama else 'not running'}")

    if args.dry_run:
        try:
            import torch, diffusers, transformers, peft  # noqa: F401
            log(f"imports OK: torch {torch.__version__} (cuda build {torch.version.cuda}), diffusers {diffusers.__version__}, "
                f"transformers {transformers.__version__}, peft {peft.__version__}")
            log(f"torch.cuda.is_available(): {torch.cuda.is_available()}")
        except Exception as exc:  # noqa: BLE001
            log(f"IMPORT ERROR: {exc!r}")
            return 3
        for it in items:
            n_var = it["variants"] or variants
            guide = f"  guide={it['guide_png']} strength={it['strength']}" if it["guide_png"] else ""
            log(f"  [{it['category']}] {it['id']} {it['size'][0]}x{it['size'][1]} x{n_var}{guide}")
            log(f"      prompt: {build_prompt(m, it)}")
        log(f"negative: {m['negative_prompt']}")
        ok = not cache_problems
        log("DRY RUN " + ("OK" if ok else "FAILED"))
        return 0 if ok else 3

    out = args.out
    for sub in ("raw", "cutout", "snapped", "banded"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    by_cat: dict[str, list[dict]] = {}
    for it in items:
        by_cat.setdefault(it["category"], []).append(it)

    if not args.sheets_only:
        todo = []
        for it, k, seed in jobs:
            snapped = out / "snapped" / it["category"] / f"{it['id']}_v{k}.png"
            if args.resume and snapped.exists() and (out / "raw" / it["category"] / f"{it['id']}_v{k}.png").exists():
                continue
            todo.append((it, k, seed))
        log(f"to generate: {len(todo)} (skipping {len(jobs) - len(todo)} existing)")

        if todo:
            if llama and not args.force:
                log("REFUSING TO START: llama-server.exe is running (PID " + ",".join(map(str, llama)) +
                    ") and holds most of the 12 GB VRAM.")
                log("Stop llama-server first, or run:  powershell -File D:\\LLM\\art-gen\\run-art-batch.ps1 -SwapLlama")
                log("(or pass --force if you know the GPU is free)")
                return 4
            if cache_problems:
                for p in cache_problems:
                    log("  - " + p)
                return 3
            t0 = time.time()
            gen = Generator(args.steps, args.guidance, args.lora_scale)
            log(f"pipeline loaded in {time.time() - t0:.1f}s")
            index_path = out / "index.json"
            index = json.loads(index_path.read_text()) if index_path.exists() else {}
            for n, (it, k, seed) in enumerate(todo, 1):
                cat, iid = it["category"], it["id"]
                for sub in ("raw", "cutout", "snapped", "banded"):
                    (out / sub / cat).mkdir(parents=True, exist_ok=True)
                prompt = build_prompt(m, it)
                t1 = time.time()
                raw = gen.generate(prompt, m["negative_prompt"], seed, it["guide_png"], it["strength"])
                raw.save(out / "raw" / cat / f"{iid}_v{k}.png")
                cut = remove_background(raw, bg)
                cut.save(out / "cutout" / cat / f"{iid}_v{k}.png")
                size = (int(it["size"][0]), int(it["size"][1]))
                snapped = snap_to_grid(crop_and_fit(cut, size), size)
                snapped.save(out / "snapped" / cat / f"{iid}_v{k}.png")
                to_banded_gray(snapped).save(out / "banded" / cat / f"{iid}_v{k}.png")
                opaque = int((np.asarray(snapped)[:, :, 3] > 0).sum())
                index[f"{cat}/{iid}_v{k}"] = {
                    "id": iid, "category": cat, "slot": it["slot"], "item_class": it["item_class"],
                    "size": list(size), "variant": k, "seed": seed, "prompt": prompt,
                    "guide_png": it["guide_png"], "opaque_pixels": opaque,
                }
                index_path.write_text(json.dumps(index, indent=2))
                warn = "  WARNING: empty after background removal" if opaque == 0 else ""
                log(f"[{n}/{len(todo)}] {cat}/{iid}_v{k} seed={seed} {time.time() - t1:.1f}s{warn}")

    sheets = build_contact_sheets(out, by_cat, variants)
    for s in sheets:
        log(f"contact sheet: {s}")
    log("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
