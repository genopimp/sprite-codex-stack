# -*- coding: utf-8 -*-
"""FX2: full layer editor operations on an open effect's working copy.

Every edit applies to the working spec, is validated (fx_spec rules) and is
saved to working.json atomically. An edit that would make the spec invalid
is rejected: nothing is written and the errors come back so the UI can show
them next to the field. Mode switches (procedural <-> sprite/flipbook) never
remove the other mode's fields, so switching back restores them.
"""
from __future__ import annotations

import copy

import fx_history
import fx_preview
import fx_spec
import fx_store
from fx_store import FxStoreError

# Top-level fields the editor is allowed to change (FX2 scope).
TOP_EDITABLE = ("name", "duration_budget_ms", "time_scale")
TOP_TYPES = {"name": "string", "duration_budget_ms": "number",
             "time_scale": "number"}

# Fields that must not be changed in place (add/remove the layer instead).
LAYER_PROTECTED = ("id", "kind")

# Value types per field, used to reject clearly wrong edits early.
_COMMON_TYPES = {"enabled": "bool", "start_ms": "number",
                 "duration_ms": "number", "z": "number"}
KIND_TYPES = {
    "projectile": {"mode": "string", "sprite_art": "string",
                   "color": "string", "width_px": "number",
                   "length_px": "number", "segments": "number",
                   "jitter": "number", "speed_px_per_s": "number",
                   "travel_ms": "number", "arc_height_px": "number",
                   "easing": "string", "rotate_to_path": "bool",
                   "spin_deg_per_s": "number", "scale_start": "number",
                   "scale_end": "number"},
    "trail": {"mode": "string", "amount": "number", "lifetime_ms": "number",
              "spread_deg": "number", "speed": "number", "gravity": "number",
              "size_start": "number", "size_end": "number",
              "sprite_art": "string", "color_ramp": "array",
              "stamp_interval_ms": "number"},
    "impact": {"flipbook_art": "string", "frame_count": "number",
               "frame_ms": "number", "loop": "bool", "shape": "string",
               "shape_color": "string", "shape_radius_px": "number",
               "burst_count": "number", "burst_color": "string",
               "flash_color": "string", "flash_ms": "number",
               "flash_radius_px": "number", "decal_art": "string"},
    "residue": {"art": "string", "blob_radius_px": "number",
                "color": "string", "linger_turns": "number",
                "fade_ms": "number", "alpha": "number"},
    "spawn": {"art": "string", "shape": "string", "count": "number",
              "scatter_radius_px": "number", "scatter_ms": "number",
              "motion": "string", "lifetime_ms": "number", "fade": "bool"},
    "shake": {"amplitude_px": "number", "frequency": "number"},
    "flash": {"color": "string", "ms": "number", "alpha": "number"},
    "light": {"color": "string", "radius_px": "number", "energy": "number",
              "flicker": "bool"},
    "sound_cue": {"cue_id": "string"},
}

# Ready-made defaults so "add layer" produces a layer that validates.
KIND_DEFAULTS = {
    "projectile": {"mode": "line", "color": "#ffffff", "width_px": 4,
                   "length_px": 16, "speed_px_per_s": 480,
                   "easing": "linear"},
    "trail": {"mode": "particles", "amount": 12, "lifetime_ms": 300,
              "spread_deg": 20, "speed": 20, "gravity": 0,
              "size_start": 4, "size_end": 1,
              "color_ramp": [{"color": "#ffffff", "position": 0}]},
    "impact": {"shape": "ring", "shape_color": "#ffffff",
               "shape_radius_px": 12},
    "residue": {"blob_radius_px": 8, "color": "#ffffff", "linger_turns": 1,
                "fade_ms": 300, "alpha": 1.0},
    "spawn": {"shape": "circle", "count": 4, "motion": "scatter",
              "scatter_radius_px": 24, "lifetime_ms": 400, "fade": True},
    "shake": {"amplitude_px": 4, "frequency": 8},
    "flash": {"color": "#ffffff", "ms": 60, "alpha": 0.6},
    "light": {"color": "#ffffff", "radius_px": 48, "energy": 1.0,
              "flicker": False},
    "sound_cue": {"cue_id": "impact"},
}


def _type_ok(type_name, value) -> bool:
    if type_name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if type_name == "bool":
        return isinstance(value, bool)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "array":
        return isinstance(value, list)
    return True


def _field_type(kind: str, field: str):
    if field in _COMMON_TYPES:
        return _COMMON_TYPES[field]
    return KIND_TYPES.get(kind, {}).get(field)
# ---------------------------------------------------------- internals
def _spec_for_edit(store, effect_id, theme):
    """Working copy of the effect; shipped effects are opened on demand."""
    effect_id = fx_store.check_effect_id(effect_id)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    if not store.working_path(effect_id, theme).is_file():
        store.open_effect(effect_id, theme)  # raises KeyError when unknown
    return fx_spec.load_spec(store.working_path(effect_id, theme)), theme


def _find_layer(layers, layer_id):
    for i, layer in enumerate(layers):
        if isinstance(layer, dict) and layer.get("id") == layer_id:
            return i, layer
    raise FxStoreError(f"unknown layer id '{layer_id}'")


def _unique_layer_id(layers, kind: str) -> str:
    taken = {l.get("id") for l in layers if isinstance(l, dict)}
    n = 1
    while f"{kind}_{n}" in taken:
        n += 1
    return f"{kind}_{n}"


def _apply(store, effect_id, mutate, theme, field=None, label="edit"):
    """Apply one edit to a copy: validate, then save atomically or reject."""
    spec, theme = _spec_for_edit(store, effect_id, theme)
    draft = copy.deepcopy(spec)
    mutate(draft)
    # parse_spec re-checks field types on the draft (common + top fields);
    # validate_spec applies the game's semantic rules.
    extra: list[str] = []
    try:
        fx_spec.parse_spec(fx_spec.to_json(draft))
    except fx_spec.FxSpecError as exc:
        extra.append(str(exc))
    validation = fx_spec.validate_spec(draft, store._known_art_ids(theme))
    if extra or not validation["valid"]:
        errors = list(dict.fromkeys(extra + validation["errors"]))
        # FX4: the rejected edit still shows up in the preview status line
        fx_preview.note_error(store, effect_id, theme, errors)
        return {"ok": False, "saved": False, "id": effect_id,
                "theme": theme, "field": field, "spec": draft,
                "errors": errors,
                "warnings": validation["warnings"]}
    path = store.working_path(effect_id, theme)
    # FX3: the state this edit replaces goes on the on-disk undo stack
    fx_history.record(store, effect_id, theme, spec, label)
    fx_spec.save_spec(draft, path)  # temp file + replace: never half-written
    # FX4: the running Godot preview reloads on this atomic replace
    fx_preview.note_write(store, effect_id, theme)
    result = {"ok": True, "saved": True, "id": effect_id, "theme": theme,
              "field": field, "spec": draft, "errors": [],
              "warnings": validation["warnings"], "working_path": str(path)}
    result["history"] = fx_history.state(store, effect_id, theme)
    return result
# ---------------------------------------------------------- structural edits
def add_layer(store, effect_id, kind, layer=None, theme=None) -> dict:
    """Append a new layer of any kind, with defaults or caller overrides."""
    kind = str(kind or "").strip()
    if kind not in fx_spec.LAYER_KINDS:
        raise FxStoreError(
            f"unknown layer kind '{kind}' "
            f"(expected one of: {', '.join(fx_spec.LAYER_KINDS)})")
    if layer is not None and not isinstance(layer, dict):
        raise FxStoreError("layer must be a JSON object")
    if layer is not None and layer.get("kind") not in (None, kind):
        raise FxStoreError("layer kind does not match the requested kind")

    def mutate(spec):
        layers = spec.setdefault("layers", [])
        if not isinstance(layers, list):
            raise FxStoreError("spec 'layers' must be an array")
        base = {"id": _unique_layer_id(layers, kind), "kind": kind,
                "enabled": True, "start_ms": 0, "duration_ms": 100, "z": 0}
        base.update(copy.deepcopy(KIND_DEFAULTS.get(kind, {})))
        if layer:
            override = copy.deepcopy(layer)
            lid = override.get("id")
            if lid is not None and any(
                    isinstance(l, dict) and l.get("id") == lid
                    for l in layers):
                raise FxStoreError(f"duplicate layer id '{lid}'")
            base.update(override)
        layers.append(base)

    return _apply(store, effect_id, mutate, theme, label=f"add {kind}")


def remove_layer(store, effect_id, layer_id, theme=None) -> dict:
    layer_id = str(layer_id or "")

    def mutate(spec):
        layers = spec.get("layers") or []
        i, _ = _find_layer(layers, layer_id)
        layers.pop(i)

    return _apply(store, effect_id, mutate, theme,
                  label=f"remove {layer_id}")


def duplicate_layer(store, effect_id, layer_id, theme=None) -> dict:
    """Copy a layer (same fields, fresh id) right after the original."""
    layer_id = str(layer_id or "")

    def mutate(spec):
        layers = spec.setdefault("layers", [])
        i, layer = _find_layer(layers, layer_id)
        clone = copy.deepcopy(layer)
        base_id = f"{layer_id}_copy"
        taken = {l.get("id") for l in layers if isinstance(l, dict)}
        n, new_id = 1, base_id
        while new_id in taken:
            n += 1
            new_id = f"{base_id}{n}"
        clone["id"] = new_id
        layers.insert(i + 1, clone)

    return _apply(store, effect_id, mutate, theme,
                  label=f"duplicate {layer_id}")
def move_layer(store, effect_id, layer_id, direction=None, index=None,
               theme=None) -> dict:
    """Reorder a layer: direction 'up'/'down' or an absolute index."""
    layer_id = str(layer_id or "")

    def mutate(spec):
        layers = spec.setdefault("layers", [])
        i, layer = _find_layer(layers, layer_id)
        if direction in ("up", "down"):
            j = i - 1 if direction == "up" else i + 1
            if j < 0 or j >= len(layers):
                raise FxStoreError(
                    f"layer '{layer_id}' is already at the "
                    f"{'top' if direction == 'up' else 'bottom'}")
        elif index is None:
            raise FxStoreError("move needs a direction ('up'/'down') "
                               "or an index")
        else:
            try:
                j = int(index)
            except (TypeError, ValueError):
                raise FxStoreError("index must be a whole number")
            if j < 0 or j >= len(layers):
                raise FxStoreError(f"index {j} is out of range")
        layers.insert(j, layers.pop(i))

    return _apply(store, effect_id, mutate, theme,
                  label=f"move {layer_id}")


def set_layer_enabled(store, effect_id, layer_id, enabled, theme=None) -> dict:
    layer_id = str(layer_id or "")
    if not isinstance(enabled, bool):
        raise FxStoreError("enabled must be a boolean")

    def mutate(spec):
        layers = spec.get("layers") or []
        _, layer = _find_layer(layers, layer_id)
        layer["enabled"] = enabled

    return _apply(store, effect_id, mutate, theme,
                  label=f"{'enable' if enabled else 'disable'} {layer_id}")


# ---------------------------------------------------------- field edits
def set_layer_field(store, effect_id, layer_id, field, value,
                    theme=None) -> dict:
    """Set one field of one layer. value None removes the field.

    Mode switches keep the other mode's fields (nothing is removed), so
    switching back restores the previous look.
    """
    layer_id = str(layer_id or "")
    field = str(field or "").strip()
    if not field:
        raise FxStoreError("a field name is required")
    if field in LAYER_PROTECTED:
        raise FxStoreError(
            f"field '{field}' cannot be changed; "
            "remove and add the layer instead")

    def mutate(spec):
        layers = spec.get("layers") or []
        _, layer = _find_layer(layers, layer_id)
        if value is not None:
            t = _field_type(layer.get("kind") or "", field)
            if t is not None and not _type_ok(t, value):
                raise FxStoreError(f"field '{field}' must be a {t}")
        if value is None:
            layer.pop(field, None)
        else:
            layer[field] = copy.deepcopy(value)

    return _apply(store, effect_id, mutate, theme, field=field,
                  label=f"field {layer_id}.{field}")


def set_top_field(store, effect_id, field, value, theme=None) -> dict:
    """Edit a top-level field: name, duration_budget_ms or time_scale."""
    field = str(field or "").strip()
    if field not in TOP_EDITABLE:
        raise FxStoreError(
            f"field '{field}' is not editable here "
            f"(expected one of: {', '.join(TOP_EDITABLE)})")
    t = TOP_TYPES[field]
    if not _type_ok(t, value):
        raise FxStoreError(f"field '{field}' must be a {t}")

    def mutate(spec):
        spec[field] = copy.deepcopy(value)

    return _apply(store, effect_id, mutate, theme, field=field,
                  label=f"field {field}")