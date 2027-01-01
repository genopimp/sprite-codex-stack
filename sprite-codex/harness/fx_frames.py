# -*- coding: utf-8 -*-
"""FX6: frame sequences derived programmatically from a still PNG.

Multi-frame FLUX output is never used: flipbook strips and particle sprite
sheets are built from one chosen still by scaling, rotating, alpha fading,
dissolving (noise threshold) and tinting over time. Every frame keeps the
requested frame size, so strips are exactly count * size wide and sheets
cols * rows cells. Built strips/sheets are saved into the working art
folder under a derived art id, which the existing /api/fx/art route serves
as the strip preview.
"""
from __future__ import annotations

import re

import fx_art
import fx_canvas
import fx_spec

FRAME_KINDS = ("scale", "rotate", "fade", "dissolve", "tint")
DEFAULT_FRAME_SIZE = 64
MAX_FRAMES = 64
DEFAULT_TINT = "#e8d9a0"
# strip file names must stay valid art ids (fx_canvas.ART_ID_RE, max 64)
_STRIP_SUFFIX_RE = re.compile(r"[^A-Za-z0-9._-]+")


def frame_t(i: int, count: int) -> float:
    """Position of frame i in [0, 1]; a single frame sits at 0."""
    count = max(1, int(count))
    if count <= 1:
        return 0.0
    return max(0.0, min(1.0, i / (count - 1)))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _fit(img, size):
    """Resize to (w, h) with crisp nearest sampling, keep RGBA."""
    from PIL import Image
    img = img.convert("RGBA")
    w, h = int(size[0]), int(size[1])
    if img.size == (w, h):
        return img
    return img.resize((w, h), Image.Resampling.NEAREST)


def _padded(img, size):
    """Fit content inside size on a transparent canvas of that size."""
    img = _fit(img, size)
    w, h = int(size[0]), int(size[1])
    from PIL import Image
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.alpha_composite(img)
    return out


def scale_frame(img, t: float, size, scale_start=1.0, scale_end=0.25):
    """Content scaled linearly from scale_start to scale_end over t."""
    from PIL import Image
    s = max(0.02, _lerp(float(scale_start), float(scale_end), t))
    w, h = int(size[0]), int(size[1])
    base = _padded(img, size)
    cw, ch = max(1, int(round(w * s))), max(1, int(round(h * s)))
    small = base.resize((cw, ch), Image.Resampling.NEAREST)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.alpha_composite(small, ((w - cw) // 2, (h - ch) // 2))
    return out


def rotate_frame(img, t: float, size, angle_start=0.0, angle_end=360.0):
    """Content rotated linearly (degrees) inside a fixed square frame."""
    from PIL import Image
    angle = _lerp(float(angle_start), float(angle_end), t)
    return _padded(img, size).rotate(angle % 360.0,
                                     resample=Image.Resampling.NEAREST,
                                     expand=False)
def alpha_fade_frame(img, t: float, size, alpha_start=1.0, alpha_end=0.0):
    """Alpha channel multiplied by a linear fade over t."""
    import numpy as np
    from PIL import Image
    a = np.asarray(_padded(img, size)).copy()
    factor = max(0.0, min(1.0, _lerp(float(alpha_start),
                                     float(alpha_end), t)))
    a[:, :, 3] = (a[:, :, 3].astype(np.float64) * factor).round().astype(np.uint8)
    return Image.fromarray(a, "RGBA")


def dissolve_frame(img, t: float, size, seed: int = 0):
    """Noise-threshold dissolve: a pixel survives while noise >= t.

    The noise field is deterministic (fixed seed), so t=0 keeps every
    pixel and t=1 dissolves the whole sprite away.
    """
    import numpy as np
    from PIL import Image
    a = np.asarray(_padded(img, size)).copy()
    rng = np.random.default_rng(int(seed) & 0x7FFFFFFF)
    noise = rng.random(a.shape[:2])
    keep = noise >= max(0.0, min(1.0, t))
    a[:, :, 3] = np.where(keep, a[:, :, 3], 0).astype(np.uint8)
    return Image.fromarray(a, "RGBA")


def _hex_color(value):
    s = str(value or DEFAULT_TINT).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        s = DEFAULT_TINT.lstrip("#")
    try:
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (232, 217, 160)


def tint_frame(img, t: float, size, color=DEFAULT_TINT):
    """Blend RGB linearly toward `color` over t, alpha untouched."""
    import numpy as np
    from PIL import Image
    a = np.asarray(_padded(img, size)).copy()
    r, g, b = _hex_color(color)
    tt = max(0.0, min(1.0, t))
    for ch, target in ((0, r), (1, g), (2, b)):
        a[:, :, ch] = (a[:, :, ch].astype(np.float64) * (1 - tt)
                       + target * tt).round().astype(np.uint8)
    return Image.fromarray(a, "RGBA")


_KIND_FUNCS = {
    "scale": scale_frame,
    "rotate": rotate_frame,
    "fade": alpha_fade_frame,
    "dissolve": dissolve_frame,
    "tint": tint_frame,
}


def derive_frames(img, kind: str, count: int, size, params=None) -> list:
    """The frame list for one kind: every frame is a full-size RGBA image."""
    kind = str(kind or "").strip().lower()
    if kind not in FRAME_KINDS:
        raise ValueError(f"unknown frame kind '{kind}' "
                         f"(use one of {', '.join(FRAME_KINDS)})")
    count = int(count)
    if count < 1 or count > MAX_FRAMES:
        raise ValueError(f"frame count must be 1..{MAX_FRAMES}")
    w, h = int(size[0]), int(size[1])
    if w < 1 or h < 1:
        raise ValueError("frame size must be positive")
    params = params if isinstance(params, dict) else {}
    func = _KIND_FUNCS[kind]
    return [func(img, frame_t(i, count), (w, h), **params)
            for i in range(count)]
def build_strip(frames, frame_size=None):
    """Horizontal flipbook strip: frames side by side, left to right."""
    from PIL import Image
    if not frames:
        raise ValueError("no frames to build")
    fw, fh = frames[0].size
    strip = Image.new("RGBA", (fw * len(frames), fh), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        strip.alpha_composite(f.convert("RGBA"), (i * fw, 0))
    return strip


def build_sheet(frames, cols: int, frame_size=None):
    """Particle sprite sheet: frames in a grid, `cols` per row."""
    from PIL import Image
    if not frames:
        raise ValueError("no frames to build")
    cols = max(1, min(int(cols), len(frames)))
    rows = (len(frames) + cols - 1) // cols
    fw, fh = frames[0].size
    sheet = Image.new("RGBA", (fw * cols, fh * rows), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        sheet.alpha_composite(f.convert("RGBA"),
                              ((i % cols) * fw, (i // cols) * fh))
    return sheet


def strip_name(art_id: str, kind: str, count: int, size, sheet=False,
               cols=None) -> str:
    """Derived art id for a built strip/sheet; always a valid art id."""
    suffix = f"__{'sheet' if sheet else 'strip'}_{kind}_{count}_{size[0]}x{size[1]}"
    if sheet and cols:
        suffix += f"_c{int(cols)}"
    name = f"{art_id}{suffix}"
    if len(name) > 64:  # art ids cap at 64 chars (fx_canvas.ART_ID_RE)
        name = art_id[:max(1, 64 - len(suffix))] + suffix
    return _STRIP_SUFFIX_RE.sub("-", name)[:64]


def _png_bytes(img) -> bytes:
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build(store, effect_id, art_id, kind, count=8, size=DEFAULT_FRAME_SIZE,
          cols=None, params=None, theme=None) -> dict:
    """Derive frames from the chosen still and save the strip/sheet PNG.

    The still must already be assigned (working art or theme art). The
    result lands in the working art folder under a derived art id, so the
    existing /api/fx/art route serves it as the strip preview URL.
    """
    art_id = fx_canvas._check_art_id(art_id)
    if not art_id:
        raise fx_art.FxArtError(f"invalid art id '{art_id}'")
    kind = str(kind or "").strip().lower()
    if kind not in FRAME_KINDS:
        raise fx_art.FxArtError(f"unknown frame kind '{kind}' "
                                f"(use one of {', '.join(FRAME_KINDS)})")
    try:
        count = int(count)
        if isinstance(size, (list, tuple)) and len(size) >= 2:
            w, h = int(size[0]), int(size[1])
        else:
            # scalar: one uniform square frame size
            w = h = int(size)
    except (TypeError, ValueError):
        raise fx_art.FxArtError("invalid frame count or size")
    if not 1 <= count <= MAX_FRAMES:
        raise fx_art.FxArtError(f"frame count must be 1..{MAX_FRAMES}")
    if not 1 <= w <= 512 or not 1 <= h <= 512:
        raise fx_art.FxArtError("frame size must be 1..512 px")
    still = fx_canvas.resolve_art_file(store, effect_id, art_id, theme)
    if still is None:
        raise fx_art.FxArtError(
            f"no PNG chosen for art '{art_id}' - generate, upload or pick "
            "one first")
    from PIL import Image
    img = Image.open(still)
    img.load()
    frames = derive_frames(img, kind, count, (w, h), params)
    sheet = cols is not None
    try:
        cols_n = int(cols) if sheet else None
    except (TypeError, ValueError):
        raise fx_art.FxArtError("invalid sheet column count")
    out = build_sheet(frames, cols_n) if sheet else build_strip(frames)
    name = strip_name(art_id, kind, count, (w, h), sheet=sheet, cols=cols_n)
    dest_dir = store.work_dir(effect_id, theme) / "art"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{name}.png"
    fx_spec.write_bytes_atomic(dest, _png_bytes(out))
    return {
        "ok": True,
        "id": effect_id,
        "art": art_id,
        "kind": kind,
        "frames": count,
        "frame_size": [w, h],
        "sheet": bool(sheet),
        "cols": cols_n if sheet else None,
        "art_id": name,
        "path": str(dest),
        "url": fx_canvas.art_url(effect_id, name, theme),
        "size": [int(out.width), int(out.height)],
    }