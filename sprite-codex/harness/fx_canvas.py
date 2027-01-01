# -*- coding: utf-8 -*-
"""FX5: data behind the fast in-browser canvas preview.

The Tuner tab plays the working spec approximately on a <canvas>. This module
resolves the spec (working copy, else shipped) plus every art id the layers
reference to a URL the browser can load, so the canvas can draw chosen PNGs
when present and procedural shapes otherwise.

Art resolution order for one effect:
  1. the working art folder  fx_work/<theme>/<effect_id>/art/<art_id>.png
  2. the theme pack           <game repo>/data/themes/<theme>/fx/art/<art_id>.png
Missing art is not an error: the URL comes back null and the canvas falls
back to procedural shapes. Nothing here ever writes into the game repo.
"""
from __future__ import annotations

import re
from pathlib import Path

import fx_spec
import fx_store

ART_URL_PATH = "/api/fx/art"
ART_EXTS = (".png",)
ART_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

# which layer fields hold art ids, per layer kind
ART_FIELDS = {
    "projectile": ("sprite_art",),
    "trail": ("sprite_art",),
    "impact": ("flipbook_art", "decal_art"),
    "residue": ("art",),
    "spawn": ("art",),
}


def _check_art_id(art_id) -> str:
    art_id = str(art_id or "").strip()
    if not ART_ID_RE.match(art_id) or ".." in art_id:
        return ""
    return art_id


def art_url(effect_id, art_id, theme=None) -> str:
    """URL the canvas loads one art id through (served by /api/fx/art)."""
    from urllib.parse import quote
    return (f"{ART_URL_PATH}?id={quote(str(effect_id))}"
            f"&theme={quote(str(theme or ''))}"
            f"&art={quote(str(art_id))}")


def resolve_art_file(store, effect_id, art_id, theme=None):
    """Path of the PNG for one art id, or None when no art was chosen.

    Working art folder first, then the theme's fx/art folder. Invalid ids
    are rejected quietly (None) - a missing picture must never break the
    preview data.
    """
    art_id = _check_art_id(art_id)
    if not art_id:
        return None
    effect_id = fx_store.check_effect_id(effect_id)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    folders = [store.work_dir(effect_id, theme) / "art",
               store.theme_fx_dir(theme) / "art"]
    for folder in folders:
        for ext in ART_EXTS:
            p = Path(folder) / f"{art_id}{ext}"
            if p.is_file():
                return p
    return None


def collect_art_ids(spec) -> list:
    """Every art id referenced by the spec's layers, sorted and deduped."""
    seen = set()
    for layer in (spec.get("layers") or []):
        if not isinstance(layer, dict):
            continue
        for field in ART_FIELDS.get(layer.get("kind"), ()):
            art_id = _check_art_id(layer.get(field))
            if art_id:
                seen.add(art_id)
    return sorted(seen)


def timeline_ms(spec) -> float:
    """Total length of the effect in ms: latest layer end, at least the
    duration budget. Used as the canvas scrubber range."""
    budget = spec.get("duration_budget_ms")
    total = float(budget) if isinstance(budget, (int, float)) \
        and not isinstance(budget, bool) else 0.0
    for layer in (spec.get("layers") or []):
        if not isinstance(layer, dict):
            continue
        start = layer.get("start_ms")
        dur = layer.get("duration_ms")
        end = (float(start) if isinstance(start, (int, float))
               and not isinstance(start, bool) else 0.0) + \
            (float(dur) if isinstance(dur, (int, float))
             and not isinstance(dur, bool) else 0.0)
        total = max(total, end)
    return total


def preview_data(store, effect_id, theme=None) -> dict:
    """Resolved spec plus art URLs for the canvas preview.

    Raises KeyError for an unknown effect and fx_spec.FxSpecError for an
    unparseable spec; fx_api maps both to 404/400.
    """
    effect_id = fx_store.check_effect_id(effect_id)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    wpath = store.working_path(effect_id, theme)
    if wpath.is_file():
        spec = fx_spec.load_spec(wpath)
    else:
        spath = store.shipped_path(effect_id, theme)
        if not spath.is_file():
            raise KeyError(effect_id)
        spec = fx_spec.load_spec(spath)
    art = {}
    for art_id in collect_art_ids(spec):
        p = resolve_art_file(store, effect_id, art_id, theme)
        art[art_id] = art_url(effect_id, art_id, theme) if p else None
    time_scale = spec.get("time_scale")
    if not isinstance(time_scale, (int, float)) or isinstance(time_scale, bool):
        time_scale = fx_spec.DEFAULT_TIME_SCALE
    return {
        "ok": True,
        "id": effect_id,
        "theme": theme,
        "spec": spec,
        "art": art,
        "duration_ms": timeline_ms(spec),
        "time_scale": time_scale,
        "approximate": True,
    }