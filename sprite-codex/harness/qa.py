# -*- coding: utf-8 -*-
"""Automated Qwen visual QA: image prep, rubric call, robust score parsing."""
from __future__ import annotations

import base64
import json
import re

from prompts import LLAMA_URL, http_json_post

UPSCALE = 4  # 64x64 -> 256x256, nearest neighbour only (crisp pixels)
MAX_QA_SIDE = 512  # cap so a 256x144 backdrop is not sent at 1024x576

SCORE_KEYS = ("accuracy", "render_quality", "anchor_ease", "style_cohesion")
WEIGHTS = {"accuracy": 0.30, "render_quality": 0.25, "anchor_ease": 0.20,
           "style_cohesion": 0.25}
PASS_THRESHOLD = 6.0

RUBRIC = (
    "You are a strict pixel-art sprite QA reviewer for a 16-bit dark-surreal RPG. "
    "You are shown a rendered sprite (nearest-neighbour upscaled on a checkerboard) "
    "and its original description. Score the sprite on a 1-10 integer scale:\n"
    "- accuracy: accuracy to the description and key visual motifs\n"
    "- render_quality: silhouette clarity, pixel-art readability, cutout cleanliness, "
    "no split/garbled artifacts\n"
    "- anchor_ease: ease of defining attachment/socket anchor points (clear limbs, "
    "head, core, orientation)\n"
    "- style_cohesion: fits a crisp 16-bit RPG pixel-art sprite aesthetic\n"
    "Respond with ONLY a JSON object, no markdown, exactly like:\n"
    '{"accuracy": 7, "render_quality": 8, "anchor_ease": 6, "style_cohesion": 7, '
    '"notes": "1-2 sentence visual critique", "pass_flag": true}'
)


class _BackdropFlag(int):
    """Truthy opaque flag marking a single backdrop frame rather than a tile."""


BACKDROP = _BackdropFlag(1)


def rubric_text(opaque: bool = False) -> str:
    """QA rubric for an asset. Tile/backdrop entries are intentionally fully
    opaque frames: the cutout-cleanliness demand is replaced by full-frame
    coverage so missing transparency is never penalised for them."""
    if not opaque:
        return RUBRIC
    text = RUBRIC.replace(
        "render_quality: silhouette clarity, pixel-art readability, cutout cleanliness, "
        "no split/garbled artifacts",
        "render_quality: pixel-art readability and even full-frame coverage "
        "(this asset is an intentionally opaque tile/backdrop with no cutout; "
        "the absence of transparency is NOT a flaw), no split/garbled artifacts")
    anchor = ("anchor_ease: ease of defining attachment/socket anchor points (clear limbs, "
              "head, core, orientation)")
    shown = "You are shown a rendered sprite (nearest-neighbour upscaled on a checkerboard) "
    if isinstance(opaque, _BackdropFlag):
        text = text.replace(anchor, "anchor_ease: how well this single backdrop works behind "
                                    "game UI (readable shapes, calm composition)")
        return text.replace(shown, "You are shown one rendered backdrop scene, which is "
                                   "never tiled or repeated, ")
    text = text.replace(anchor, "anchor_ease: how seamlessly this terrain tile repeats "
                                "(no visible seams, borders or grid lines)")
    return text.replace(shown, "You are shown a rendered terrain tile repeated 2x2 ")


def prepare_qa_image(snapped_path, upscale: int = UPSCALE):
    """Upscale crisp (nearest) and composite onto a neutral checkerboard so
    the vision encoder sees pixel structure without blurry interpolation.
    Returns a PIL RGB image."""
    from PIL import Image
    im = Image.open(snapped_path).convert("RGBA")
    upscale = max(1, min(int(upscale), MAX_QA_SIDE // max(im.width, im.height, 1)))
    big = im.resize((im.width * upscale, im.height * upscale), Image.Resampling.NEAREST)
    cell = 8 * upscale
    board = Image.new("RGBA", big.size)
    px = board.load()
    for y in range(0, big.height, cell):
        for x in range(0, big.width, cell):
            shade = (52, 52, 58, 255) if ((x // cell + y // cell) % 2 == 0) else (38, 38, 42, 255)
            for yy in range(y, min(y + cell, big.height)):
                for xx in range(x, min(x + cell, big.width)):
                    px[xx, yy] = shade
    board.alpha_composite(big)
    return board.convert("RGB")


def tile_repeat_preview(img):
    """2x2 repeat of a prepared tile image, so QA can see seams. Anything
    that is not a PIL image is returned unchanged."""
    from PIL import Image
    if not isinstance(img, Image.Image):
        return img
    w, h = img.size
    if max(w, h) * 2 > MAX_QA_SIDE:
        f = MAX_QA_SIDE / (2 * max(w, h))
        img = img.resize((max(1, int(w * f)), max(1, int(h * f))), Image.Resampling.NEAREST)
        w, h = img.size
    out = Image.new(img.mode, (w * 2, h * 2))
    for y in (0, h):
        for x in (0, w):
            out.paste(img, (x, y))
    return out


def image_to_data_uri(img) -> str:
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def ask_qwen_score(description: str, data_uri: str, timeout: float = 180.0,
                   base_url: str | None = None, opaque: bool = False) -> dict:
    """Call Qwen chat completions (local by default, or base_url e.g.
    Monolith) with the image + rubric. Returns the raw assistant text;
    raises on transport failure (caller records error). `opaque` selects the
    tile/backdrop rubric that does not penalise missing transparency."""
    resp = http_json_post(
        (base_url or LLAMA_URL).rstrip("/") + "/v1/chat/completions",
        {
            "messages": [
                {"role": "system", "content": rubric_text(opaque)},
                {"role": "user", "content": [
                    {"type": "text", "text": f"Sprite description: {description}"},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ]},
            ],
            "temperature": 0.2,
            "max_tokens": 1024,
            "stream": False,
            # Qwen4 (--jinja) otherwise spends the whole budget inside <think>
            # and gets cut off before the JSON. Disable thinking and let
            # llama-server grammar-enforce a single JSON object.
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    return resp["choices"][0]["message"]["content"]


def _extract_json_object(text: str):
    """Strip markdown fences and recover the first balanced {...} object."""
    if not isinstance(text, str):
        raise ValueError("empty QA response")
    t = re.sub(r"```(?:json)?", " ", text, flags=re.I)
    t = t.replace("```", " ")
    start = t.find("{")
    if start < 0:
        raise ValueError("no JSON object in QA response")
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(t)):
        ch = t[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(t[start:i + 1])
    raise ValueError("unbalanced JSON object in QA response")


def _clamp_score(v, default=5):
    try:
        n = int(round(float(v)))
    except (TypeError, ValueError):
        m = re.search(r"\d+(?:\.\d+)?", str(v)) if v is not None else None
        n = int(round(float(m.group(0)))) if m else default
    return max(1, min(10, n))


def parse_scores(text: str) -> dict:
    """Parse model JSON robustly into a normalized score dict. Raises
    ValueError when no recoverable object exists."""
    obj = _extract_json_object(text)
    scores = {k: _clamp_score(obj.get(k)) for k in SCORE_KEYS}
    overall = round(sum(scores[k] * WEIGHTS[k] for k in SCORE_KEYS), 1)
    notes = obj.get("notes")
    if not isinstance(notes, str) or not notes.strip():
        notes = ""
    pf = obj.get("pass_flag")
    if not isinstance(pf, bool):
        pf = overall >= PASS_THRESHOLD
    return {
        **scores,
        "overall": overall,
        "notes": notes.strip(),
        "pass_flag": bool(pf),
        "model_overall": obj.get("overall") if isinstance(obj.get("overall"), (int, float)) else None,
    }