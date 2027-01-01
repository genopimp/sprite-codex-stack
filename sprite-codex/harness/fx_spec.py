# -*- coding: utf-8 -*-
"""Effect spec format v1: load, validate and save in Python.

Mirrors the game's rules (cancellith-alpha src/Cancellith.Core/Fx:
FxSpecDefaults, FxSpecLoader, FxSpecValidator) - same errors and warnings.
See the game's docs/fx_spec.md. Unknown fields are kept verbatim on
round-trip (the validator reports them as warnings, never drops them).
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

SCHEMA_VERSION = 1
DEFAULT_DURATION_BUDGET_MS = 200
DEFAULT_TIME_SCALE = 1.0

LAYER_KINDS = ("projectile", "trail", "impact", "residue", "spawn",
               "shake", "flash", "light", "sound_cue")
PROJECTILE_MODES = ("sprite", "line", "bolt", "none")
TRAIL_MODES = ("particles", "sprite_stamps", "none")
EASINGS = ("linear", "ease_in", "ease_out", "ease_in_out")
IMPACT_SHAPES = ("ring", "disc", "shards")
SPAWN_MOTIONS = ("scatter", "crawl", "drift", "fall")

TOP_KNOWN = ("schema_version", "id", "name", "seed",
             "duration_budget_ms", "time_scale", "layers")
LAYER_COMMON_KNOWN = ("id", "kind", "enabled", "start_ms", "duration_ms", "z")
KIND_KNOWN = {
    "projectile": ("mode", "sprite_art", "color", "width_px", "length_px",
                   "segments", "jitter", "speed_px_per_s", "travel_ms",
                   "arc_height_px", "easing", "rotate_to_path",
                   "spin_deg_per_s", "scale_start", "scale_end"),
    "trail": ("mode", "amount", "lifetime_ms", "spread_deg", "speed",
              "gravity", "size_start", "size_end", "sprite_art",
              "color_ramp", "stamp_interval_ms"),
    "impact": ("flipbook_art", "frame_count", "frame_ms", "loop", "shape",
               "shape_color", "shape_radius_px", "burst_count", "burst_color",
               "flash_color", "flash_ms", "flash_radius_px", "decal_art"),
    "residue": ("art", "blob_radius_px", "color", "linger_turns", "fade_ms",
                "alpha"),
    "spawn": ("art", "shape", "count", "scatter_radius_px", "scatter_ms",
              "motion", "lifetime_ms", "fade"),
    "shake": ("amplitude_px", "frequency"),
    "flash": ("color", "ms", "alpha"),
    "light": ("color", "radius_px", "energy", "flicker"),
    "sound_cue": ("cue_id",),
}


class FxSpecError(Exception):
    """A spec file cannot be parsed at all (bad JSON or wrong field types)."""


# ---------------------------------------------------------- typed readers
def _require(obj, key, where, kind):
    """Type-check one field like the game loader; returns the value or None."""
    if key not in obj or obj[key] is None:
        return None
    v = obj[key]
    if kind == "string" and not isinstance(v, str):
        raise FxSpecError(f"field '{key}' in {where} must be a string")
    if kind == "number" and (isinstance(v, bool) or not isinstance(v, (int, float))):
        raise FxSpecError(f"field '{key}' in {where} must be a number")
    if kind == "bool" and not isinstance(v, bool):
        raise FxSpecError(f"field '{key}' in {where} must be a boolean")
    if kind == "array" and not isinstance(v, list):
        raise FxSpecError(f"field '{key}' in {where} must be an array")
    return v


def _check_color_ramp(layer, where):
    ramp = layer.get("color_ramp")
    if ramp is None:
        return
    if not isinstance(ramp, list):
        raise FxSpecError(f"field 'color_ramp' in {where} must be an array")
    for stop in ramp:
        if not isinstance(stop, dict):
            raise FxSpecError(f"color_ramp entries in {where} must be objects")
        if not isinstance(stop.get("color"), str):
            raise FxSpecError(f"color_ramp entries in {where} need a 'color'")
        if "position" in stop and stop["position"] is not None:
            if isinstance(stop["position"], bool) or not isinstance(
                    stop["position"], (int, float)):
                raise FxSpecError(
                    f"field 'position' in color_ramp in {where} must be a number")


def _check_layer_types(layer):
    where = f"layer '{layer.get('id') or ''}'"
    _require(layer, "id", where, "string")
    _require(layer, "kind", where, "string")
    _require(layer, "enabled", where, "bool")
    _require(layer, "start_ms", where, "number")
    _require(layer, "duration_ms", where, "number")
    _require(layer, "z", where, "number")
    if layer.get("kind") == "trail":
        _check_color_ramp(layer, where)


# ---------------------------------------------------------- parse / load
def parse_spec(text: str) -> dict:
    """Parse spec JSON text; raises FxSpecError on bad JSON or field types.

    The returned dict keeps every field verbatim, unknown ones included.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FxSpecError(f"spec is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise FxSpecError("an effect spec must be a JSON object")
    _require(data, "schema_version", "spec", "number")
    _require(data, "id", "spec", "string")
    _require(data, "name", "spec", "string")
    _require(data, "seed", "spec", "bool")
    _require(data, "duration_budget_ms", "spec", "number")
    _require(data, "time_scale", "spec", "number")
    layers = _require(data, "layers", "spec", "array")
    for layer in layers or []:
        if not isinstance(layer, dict):
            raise FxSpecError("every layer must be a JSON object")
        _check_layer_types(layer)
    return data


def load_spec(path) -> dict:
    return parse_spec(Path(path).read_text(encoding="utf-8"))


def to_json(spec: dict) -> str:
    return json.dumps(spec, ensure_ascii=False, indent=2)


def write_text_atomic(path, text: str) -> None:
    """Temp file in the same directory then os.replace: never half-written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".fx_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_bytes_atomic(path, data: bytes) -> None:
    """Same atomic contract as write_text_atomic, for PNG bytes (FX6)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".fx_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_spec(spec: dict, path) -> None:
    write_text_atomic(path, to_json(spec) + "\n")


def empty_template(effect_id: str, name: str = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "id": effect_id,
        "name": name if name else effect_id,
        "seed": False,
        "duration_budget_ms": DEFAULT_DURATION_BUDGET_MS,
        "time_scale": DEFAULT_TIME_SCALE,
        "layers": [],
    }


# ---------------------------------------------------------- manifest art ids
def load_manifest_art_ids(path) -> set | None:
    """Art ids known to a theme manifest.json, or None when there is none.

    Tolerates both flat {"<art_id>": "file.png"} and nested
    {"<art_id>": {"file": "..."}} manifest shapes.
    """
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("art"), dict):
        return set(data["art"].keys())
    return set(data.keys())


# ---------------------------------------------------------- validation
def validate_spec(spec, known_art_ids=None) -> dict:
    """Validate a spec dict; mirrors FxSpecValidator.Validate exactly.

    Returns {"valid": bool, "errors": [...], "warnings": [...]}.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(spec, dict):
        return {"valid": False,
                "errors": ["an effect spec must be a JSON object"],
                "warnings": []}

    sv = spec.get("schema_version")
    if sv is None:
        sv = 0
    if sv != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}, got {sv}")

    for key in spec.keys():
        if key not in TOP_KNOWN:
            warnings.append(f"unknown top-level field '{key}'")

    budget = spec.get("duration_budget_ms")
    if budget is None:
        budget = DEFAULT_DURATION_BUDGET_MS
    if isinstance(budget, (int, float)) and not isinstance(budget, bool) \
            and budget < 0:
        errors.append("duration_budget_ms must not be negative")

    seen: set = set()
    for layer in spec.get("layers") or []:
        if not isinstance(layer, dict):
            errors.append("every layer must be a JSON object")
            continue
        lid = layer.get("id") or ""
        where = f"layer '{lid}'"
        if lid and lid in seen:
            errors.append(f"duplicate layer id '{lid}'")
        seen.add(lid)

        kind = layer.get("kind")
        if kind not in KIND_KNOWN:
            errors.append(
                f"{where}: unknown layer kind '{kind}' "
                f"(expected one of: {', '.join(LAYER_KINDS)})")
            continue

        start = layer.get("start_ms") or 0
        dur = layer.get("duration_ms") or 0
        if isinstance(start, (int, float)) and not isinstance(start, bool) \
                and start < 0:
            errors.append(f"{where}: start_ms must not be negative")
        if isinstance(dur, (int, float)) and not isinstance(dur, bool) \
                and dur < 0:
            errors.append(f"{where}: duration_ms must not be negative")

        known = set(LAYER_COMMON_KNOWN) | set(KIND_KNOWN[kind])
        for key in layer.keys():
            if key not in known:
                warnings.append(f"{where}: unknown field '{key}'")

        _validate_kind(kind, layer, where, known_art_ids, errors, warnings)

    return {"valid": not errors, "errors": errors, "warnings": warnings}


def _check_art(art_id, where, field, known_art_ids, warnings):
    if not isinstance(art_id, str):
        return
    if art_id == "":
        warnings.append(
            f"{where}: field '{field}' is an empty art id; "
            "the procedural fallback will play")
    elif known_art_ids is not None and art_id not in known_art_ids:
        warnings.append(
            f"{where}: art id '{art_id}' (field '{field}') is missing from "
            "the manifest; the procedural fallback will play")


def _validate_kind(kind, layer, where, known_art_ids, errors, warnings):
    if kind == "projectile":
        mode = layer.get("mode")
        if mode is None:
            errors.append(f"{where}: projectile layer needs a mode "
                          "(sprite, line, bolt, none)")
            return
        if mode not in PROJECTILE_MODES:
            errors.append(f"{where}: unknown projectile mode '{mode}' "
                          "(expected sprite, line, bolt or none)")
            return
        if mode == "sprite":
            has_procedural = any(layer.get(k) is not None
                                 for k in ("color", "width_px", "length_px"))
            if not layer.get("sprite_art") and not has_procedural:
                errors.append(
                    f"{where}: projectile mode 'sprite' needs sprite_art or "
                    "procedural params (color, width_px, length_px)")
            _check_art(layer.get("sprite_art"), where, "sprite_art",
                       known_art_ids, warnings)
        easing = layer.get("easing")
        if easing is not None and easing not in EASINGS:
            errors.append(f"{where}: unknown easing '{easing}' "
                          "(expected linear, ease_in, ease_out or ease_in_out)")
    elif kind == "trail":
        mode = layer.get("mode")
        if mode is None:
            errors.append(f"{where}: trail layer needs a mode "
                          "(particles, sprite_stamps, none)")
            return
        if mode not in TRAIL_MODES:
            errors.append(f"{where}: unknown trail mode '{mode}' "
                          "(expected particles, sprite_stamps or none)")
            return
        if mode == "sprite_stamps" and layer.get("stamp_interval_ms") is None:
            errors.append(f"{where}: trail mode 'sprite_stamps' needs "
                          "stamp_interval_ms")
        ramp = layer.get("color_ramp")
        if isinstance(ramp, list):
            for stop in ramp:
                if isinstance(stop, dict):
                    pos = stop.get("position")
                    if isinstance(pos, (int, float)) and not isinstance(
                            pos, bool) and (pos < 0 or pos > 1):
                        errors.append(f"{where}: color_ramp positions must be "
                                      "between 0 and 1")
                        break
        _check_art(layer.get("sprite_art"), where, "sprite_art",
                   known_art_ids, warnings)
    elif kind == "impact":
        shape = layer.get("shape")
        if shape is not None and shape not in IMPACT_SHAPES:
            errors.append(f"{where}: unknown impact shape '{shape}' "
                          "(expected ring, disc or shards)")
        if not layer.get("flipbook_art") and shape is None \
                and layer.get("burst_count") is None:
            errors.append(f"{where}: impact layer needs flipbook_art, a "
                          "procedural shape or burst params")
        _check_art(layer.get("flipbook_art"), where, "flipbook_art",
                   known_art_ids, warnings)
        _check_art(layer.get("decal_art"), where, "decal_art",
                   known_art_ids, warnings)
    elif kind == "residue":
        _check_art(layer.get("art"), where, "art", known_art_ids, warnings)
    elif kind == "spawn":
        motion = layer.get("motion")
        if motion is not None and motion not in SPAWN_MOTIONS:
            errors.append(f"{where}: unknown spawn motion '{motion}' "
                          "(expected scatter, crawl, drift or fall)")
        if not layer.get("art") and layer.get("shape") is None:
            errors.append(f"{where}: spawn layer needs an art id or a "
                          "procedural shape")
        _check_art(layer.get("art"), where, "art", known_art_ids, warnings)
    # shake / flash / light carry no extra required fields;
    # sound_cue ids are free-form until a sound system exists.
    _require(layer, "kind", where, "string")
    _require(layer, "enabled", where, "bool")
    _require(layer, "start_ms", where, "number")
    _require(layer, "duration_ms", where, "number")
    _require(layer, "z", where, "number")
    if layer.get("kind") == "trail":
        _check_color_ramp(layer, where)