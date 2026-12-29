# -*- coding: utf-8 -*-
"""Build a baker-compatible manifest JSON from normalized harness entries."""
from __future__ import annotations

import json

from parser import VALID_CATEGORIES

DEFAULT_STYLE = ("16-bit SNES pixel art, isolated sprite, centered on plain "
                 "mid-grey background, crisp dark outline")
DEFAULT_NEGATIVE = ("blurry, anti-aliased, 3d render, realistic, photo, painterly, "
                    "side view, profile, isometric, sprite sheet, multiple views, "
                    "duplicate, grid, text, watermark, frame, border, floor, ground, "
                    "tile, shadow, scenery, cropped")
DEFAULT_BG = "#808080"
DEFAULT_SIZE = (64, 64)
DEFAULT_VARIANTS = 2
DEFAULT_BASE_SEED = 3000


def _desc_for(e: dict, generator: str = "sdxl") -> str:
    """Prompt text rendered for this entry. runner.py stores the exact
    generator-specific prompt in sdxl_prompt; for FLUX.2 fall back to a
    pre-optimized flux_prompt when sdxl_prompt is empty."""
    g = str(generator or "sdxl").lower()
    if g.startswith("comfy") or g.startswith("flux"):
        d = e.get("sdxl_prompt")
        if isinstance(d, str) and d.strip():
            return d
        return e.get("flux_prompt") or ""
    return e["sdxl_prompt"]


def build_manifest(entries: list, size=DEFAULT_SIZE, variants: int = DEFAULT_VARIANTS,
                   base_seed: int = DEFAULT_BASE_SEED, style: str = DEFAULT_STYLE,
                   negative_prompt: str = DEFAULT_NEGATIVE, bg_color: str = DEFAULT_BG,
                   generator: str = "sdxl") -> dict:
    """entries: normalized {id, category, slot, sdxl_prompt, ...} dicts.
    Returns a dict matching bake_art.py load_manifest expectations."""
    if not entries:
        raise ValueError("no entries to build a manifest from")
    items = []
    for e in entries:
        cat = e.get("category")
        if cat not in VALID_CATEGORIES:
            cat = "item"
        w, h = e.get("size") or size
        item = {
            "id": e["id"],
            "category": cat,
            "slot": e.get("slot") or cat,
            "size": [int(w), int(h)],
            "desc": _desc_for(e, generator),
            "name": e.get("name", e["id"]),
        }
        # Per-entry tile/backdrop metadata (SH3): carried through to the
        # manifest and results so post-processing / QA can branch per entry.
        for key in ("render_mode", "asset_kind", "batch_group"):
            if e.get(key) is not None:
                item[key] = e[key]
        items.append(item)
    return {
        "style": style,
        "negative_prompt": negative_prompt,
        "bg_color": bg_color,
        "variants": int(variants),
        "base_seed": int(base_seed),
        "items": items,
    }


def write_manifest(manifest: dict, path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)