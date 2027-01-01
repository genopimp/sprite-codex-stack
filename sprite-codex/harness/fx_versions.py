# -*- coding: utf-8 -*-
"""FX3: saved versions and the JSON diff against the working copy.

Versions live in fx_work/<theme>/<effect_id>/versions/ as
<timestamp>_<label>.json. A version file holds an envelope
{"label", "saved_at", "spec"} so the spec round-trips verbatim (unknown
fields included). Restoring a version is itself an undoable edit: the state
it replaces is pushed onto the undo stack first.
"""
from __future__ import annotations

import copy
import datetime
import json
import re

import fx_spec
from fx_store import FxStoreError

_MISSING = object()
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_LABEL_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def versions_dir(store, effect_id, theme=None):
    """fx_work/<theme>/<effect_id>/versions for one effect."""
    return store.work_dir(effect_id, theme) / "versions"


def _slug(label) -> str:
    slug = _LABEL_SLUG_RE.sub("-", str(label or "").strip()).strip("-._")
    return slug[:40] or "version"


def _check_name(name) -> str:
    name = str(name or "").strip()
    if not name.endswith(".json"):
        name += ".json"
    if not NAME_RE.match(name) or ".." in name:
        raise FxStoreError(f"invalid version name '{name}'")
    return name


def version_path(store, effect_id, theme=None, name=None) -> "object":
    return versions_dir(store, effect_id, theme) / _check_name(name)


def _pick_name(vdir, label) -> str:
    """<timestamp>_<label>.json, made unique by a counter when needed."""
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    slug = _slug(label)
    n = 1
    while True:
        name = f"{stamp}_{slug}.json" if n == 1 else \
            f"{stamp}_{slug}-{n}.json"
        if not (vdir / name).exists():
            return name
        n += 1


def _read_version(path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise FxStoreError(f"version '{path.name}' cannot be read: {exc}")
    spec = data.get("spec") if isinstance(data, dict) else None
    if not isinstance(spec, dict):
        raise FxStoreError(f"version '{path.name}' has no spec")
    return data if isinstance(data, dict) else {}, spec


def _find(store, effect_id, theme, version=None, label=None):
    """Resolve a version by file name or by the most recent one with a label."""
    vdir = versions_dir(store, effect_id, theme)
    if not vdir.is_dir():
        raise FxStoreError(f"no saved versions for effect '{effect_id}'")
    if version:
        path = vdir / _check_name(version)
        if not path.is_file():
            raise FxStoreError(f"unknown version '{version}'")
        return path
    if label:
        want = str(label).strip()
        for path in sorted(vdir.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if isinstance(data, dict) and data.get("label") == want:
                return path
        raise FxStoreError(f"no version labelled '{want}'")
    raise FxStoreError("a version name or label is required")


# ---------------------------------------------------------- save and list
def save_version(store, effect_id, theme=None, label=None) -> dict:
    """Snapshot the working copy into versions/<timestamp>_<label>.json."""
    wpath = store.working_path(effect_id, theme)
    if not wpath.is_file():
        store.open_effect(effect_id, theme)
    spec = fx_spec.load_spec(wpath)
    vdir = versions_dir(store, effect_id, theme)
    vdir.mkdir(parents=True, exist_ok=True)
    stamp = _now().isoformat(timespec="seconds")
    name = _pick_name(vdir, label)
    envelope = {"label": str(label or "").strip() or None,
                "saved_at": stamp, "spec": copy.deepcopy(spec)}
    fx_spec.write_text_atomic(vdir / name,
                              json.dumps(envelope, ensure_ascii=False,
                                         indent=2) + "\n")
    entry = _entry(store, effect_id, theme, vdir / name)
    return {"ok": True, "saved": True, "id": effect_id, "theme": theme,
            "version": name, "label": envelope["label"],
            "path": str(vdir / name), "entry": entry,
            "versions": list_versions(store, effect_id, theme)}


def _entry(store, effect_id, theme, path) -> dict:
    try:
        data, spec = _read_version(path)
        validation = fx_spec.validate_spec(spec, store._known_art_ids(theme))
        entry = {"name": path.name, "label": data.get("label"),
                 "saved_at": data.get("saved_at"), "path": str(path),
                 "bytes": path.stat().st_size,
                 "layers": len(spec.get("layers") or [])
                 if isinstance(spec.get("layers"), list) else 0,
                 "valid": validation["valid"],
                 "errors": validation["errors"]}
    except (FxStoreError, fx_spec.FxSpecError, OSError) as exc:
        entry = {"name": path.name, "label": None, "saved_at": None,
                 "path": str(path), "bytes": 0, "layers": 0,
                 "valid": False, "errors": [str(exc)]}
    working = store.working_path(effect_id, theme)
    entry["is_working"] = _same_file(path, working)
    return entry


def _same_file(a, b) -> bool:
    try:
        from pathlib import Path
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def list_versions(store, effect_id, theme=None) -> dict:
    """Every saved version, newest first."""
    vdir = versions_dir(store, effect_id, theme)
    paths = sorted(vdir.glob("*.json"), reverse=True) if vdir.is_dir() else []
    return {"ok": True, "id": effect_id, "theme": theme,
            "versions_dir": str(vdir),
            "versions": [_entry(store, effect_id, theme, p) for p in paths]}


# ---------------------------------------------------------- restore
def restore_version(store, effect_id, theme=None, version=None,
                    label=None) -> dict:
    """Restore a saved version; the edit is undoable like any other."""
    import fx_history

    path = _find(store, effect_id, theme, version, label)
    _data, spec = _read_version(path)
    fx_spec.parse_spec(fx_spec.to_json(spec))
    validation = fx_spec.validate_spec(spec, store._known_art_ids(theme))
    if not validation["valid"]:
        import fx_preview
        fx_preview.note_error(store, effect_id, theme, validation["errors"])
        return {"ok": False, "saved": False, "id": effect_id, "theme": theme,
                "version": path.name, "spec": spec,
                "errors": validation["errors"],
                "warnings": validation["warnings"]}
    wpath = store.working_path(effect_id, theme)
    if wpath.is_file():
        before = fx_spec.load_spec(wpath)
    else:
        before = None
    fx_spec.save_spec(spec, wpath)
    if before is not None:
        fx_history.record(store, effect_id, theme, before,
                          f"restore {path.stem}")
    import fx_preview
    fx_preview.note_write(store, effect_id, theme)
    return {"ok": True, "saved": True, "id": effect_id, "theme": theme,
            "version": path.name, "restored": True,
            "spec": copy.deepcopy(spec), "errors": [],
            "warnings": validation["warnings"],
            "working_path": str(wpath),
            "history": fx_history.state(store, effect_id, theme)}


# ---------------------------------------------------------- JSON diff
def _diff(a, b, path, out):
    if a is _MISSING:
        out.append({"path": path, "op": "added", "old": None, "new": b})
        return
    if b is _MISSING:
        out.append({"path": path, "op": "removed", "old": a, "new": None})
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            child = f"{path}.{key}" if path else str(key)
            _diff(a.get(key, _MISSING), b.get(key, _MISSING), child, out)
        return
    if isinstance(a, list) and isinstance(b, list):
        for i in range(max(len(a), len(b))):
            child = f"{path}[{i}]"
            _diff(a[i] if i < len(a) else _MISSING,
                  b[i] if i < len(b) else _MISSING, child, out)
        return
    if a != b or type(a) is not type(b):
        out.append({"path": path or "$", "op": "changed", "old": a, "new": b})


def diff_json(old, new, path: str = "") -> list:
    """Structured JSON diff between two specs (old = left, new = right)."""
    out: list = []
    _diff(old, new, path, out)
    return out


def render_lines(changes) -> list:
    """Human-readable one line per change, for the diff pane."""
    lines = []
    for c in changes:
        mark = {"added": "+", "removed": "-"}.get(c["op"], "~")
        where = c["path"] or "$"
        if c["op"] == "changed":
            lines.append(f"{mark} {where}: "
                         f"{json.dumps(c['old'], ensure_ascii=False)} -> "
                         f"{json.dumps(c['new'], ensure_ascii=False)}")
        elif c["op"] == "added":
            lines.append(f"{mark} {where}: "
                         f"{json.dumps(c['new'], ensure_ascii=False)}")
        else:
            lines.append(f"{mark} {where}: "
                         f"{json.dumps(c['old'], ensure_ascii=False)}")
    return lines


def diff_versions(store, effect_id, theme=None, version=None,
                  label=None) -> dict:
    """Diff a saved version against the working copy."""
    path = _find(store, effect_id, theme, version, label)
    data, vspec = _read_version(path)
    wpath = store.working_path(effect_id, theme)
    if not wpath.is_file():
        raise FxStoreError(f"no working copy for effect '{effect_id}'")
    wspec = fx_spec.load_spec(wpath)
    changes = diff_json(vspec, wspec)
    return {"ok": True, "id": effect_id, "theme": theme,
            "version": path.name, "label": data.get("label"),
            "version_path": str(path), "working_path": str(wpath),
            "equal": not changes, "change_count": len(changes),
            "changes": changes, "lines": render_lines(changes)}