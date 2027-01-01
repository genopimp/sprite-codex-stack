# -*- coding: utf-8 -*-
"""FX3: undo/redo stacks kept on disk, one pair per effect.

The stacks live in fx_work/<theme>/<effect_id>/history/ (undo.json,
redo.json), so a server restart keeps them. Every saved edit pushes the
state it replaced onto the undo stack and clears the redo stack; the limit
is 200 steps (the brief asks for at least 50).

Undo and redo write working.json through fx_spec.save_spec (temp file +
replace), exactly like a normal edit, so a live preview reloads on every
step and never sees half a file.
"""
from __future__ import annotations

import copy
import datetime
import json
from pathlib import Path

import fx_preview
import fx_spec

HISTORY_LIMIT = 200        # kept steps; the brief requires at least 50
MIN_HISTORY_LIMIT = 50     # the limit may never drop below this
_LABELS_SHOWN = 12         # recent labels returned by state()


class FxHistoryError(Exception):
    """Nothing to undo/redo, or a working copy is missing."""


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------- paths and files
def history_dir(store, effect_id, theme=None):
    """fx_work/<theme>/<effect_id>/history for one effect."""
    return store.work_dir(effect_id, theme) / "history"


def _load_stack(path) -> list:
    """Steps of one stack; a damaged or missing file simply means empty."""
    path = Path(path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    steps = data.get("steps")
    if not isinstance(steps, list):
        return []
    return [s for s in steps if isinstance(s, dict)
            and isinstance(s.get("spec"), dict)]


def _save_stack(path, steps) -> None:
    steps = list(steps)[-HISTORY_LIMIT:]
    fx_spec.write_text_atomic(
        path,
        json.dumps({"limit": HISTORY_LIMIT, "steps": steps},
                   ensure_ascii=False, indent=2) + "\n")


def _paths(store, effect_id, theme=None):
    d = history_dir(store, effect_id, theme)
    return d, d / "undo.json", d / "redo.json"


def _current(store, effect_id, theme):
    """The state on disk right now (what an undo would replace)."""
    path = store.working_path(effect_id, theme)
    if not path.is_file():
        raise FxHistoryError(f"no working copy for effect '{effect_id}'")
    return fx_spec.load_spec(path)


def _warnings(store, spec, theme):
    try:
        known = store._known_art_ids(theme)
    except Exception:                                   # pragma: no cover
        known = None
    return list(fx_spec.validate_spec(spec, known)["warnings"])


def record(store, effect_id, theme, spec, label: str = "edit") -> int:
    """Push the replaced state onto the undo stack and clear redo.

    Called by every saved edit (fx_edit, fx_store.save_effect, reset) before
    the new working.json is written.
    """
    d, undo_path, redo_path = _paths(store, effect_id, theme)
    undo_steps = _load_stack(undo_path)
    undo_steps.append({"label": str(label or "edit"), "at": _now(),
                       "spec": copy.deepcopy(spec)})
    undo_steps = undo_steps[-HISTORY_LIMIT:]
    d.mkdir(parents=True, exist_ok=True)
    _save_stack(undo_path, undo_steps)
    _save_stack(redo_path, [])
    return len(undo_steps)


def _write(store, effect_id, theme, spec):
    path = store.working_path(effect_id, theme)
    path.parent.mkdir(parents=True, exist_ok=True)
    fx_spec.save_spec(spec, path)
    # FX4: a preview watching this file reloads on the atomic replace
    fx_preview.note_write(store, effect_id, theme)
    return path


def _result(store, effect_id, theme, spec, direction, step_label) -> dict:
    path = _write(store, effect_id, theme, spec)
    return {"ok": True, "saved": True, "direction": direction,
            "step": step_label, "id": effect_id, "theme": theme,
            "spec": copy.deepcopy(spec), "errors": [],
            "warnings": _warnings(store, spec, theme),
            "working_path": str(path),
            "history": state(store, effect_id, theme)}


def state(store, effect_id, theme=None) -> dict:
    """Where the stacks are and how many steps they hold."""
    d, undo_path, redo_path = _paths(store, effect_id, theme)
    undo_steps = _load_stack(undo_path)
    redo_steps = _load_stack(redo_path)
    return {
        "ok": True,
        "id": effect_id,
        "theme": theme,
        "history_dir": str(d),
        "limit": HISTORY_LIMIT,
        "undo_count": len(undo_steps),
        "redo_count": len(redo_steps),
        "can_undo": bool(undo_steps),
        "can_redo": bool(redo_steps),
        "undo_labels": [s.get("label") or "edit"
                        for s in undo_steps[-_LABELS_SHOWN:]],
        "redo_labels": [s.get("label") or "edit"
                        for s in redo_steps[-_LABELS_SHOWN:]],
    }


def undo(store, effect_id, theme=None) -> dict:
    """Step back one edit; the replaced state goes to the redo stack."""
    d, undo_path, redo_path = _paths(store, effect_id, theme)
    undo_steps = _load_stack(undo_path)
    if not undo_steps:
        raise FxHistoryError("nothing to undo")
    redo_steps = _load_stack(redo_path)
    step = undo_steps.pop()
    label = step.get("label") or "edit"
    current = _current(store, effect_id, theme)
    _write(store, effect_id, theme, step["spec"])
    redo_steps.append({"label": label, "at": _now(),
                       "spec": copy.deepcopy(current)})
    d.mkdir(parents=True, exist_ok=True)
    _save_stack(undo_path, undo_steps)
    _save_stack(redo_path, redo_steps)
    return _result(store, effect_id, theme, step["spec"], "undo", label)


def redo(store, effect_id, theme=None) -> dict:
    """Step forward again; the replaced state goes to the undo stack."""
    d, undo_path, redo_path = _paths(store, effect_id, theme)
    redo_steps = _load_stack(redo_path)
    if not redo_steps:
        raise FxHistoryError("nothing to redo")
    undo_steps = _load_stack(undo_path)
    step = redo_steps.pop()
    label = step.get("label") or "edit"
    current = _current(store, effect_id, theme)
    _write(store, effect_id, theme, step["spec"])
    undo_steps.append({"label": label, "at": _now(),
                       "spec": copy.deepcopy(current)})
    d.mkdir(parents=True, exist_ok=True)
    _save_stack(undo_path, undo_steps)
    _save_stack(redo_path, redo_steps)
    return _result(store, effect_id, theme, step["spec"], "redo", label)


def clear(store, effect_id, theme=None) -> dict:
    """Drop both stacks for one effect."""
    d, undo_path, redo_path = _paths(store, effect_id, theme)
    d.mkdir(parents=True, exist_ok=True)
    _save_stack(undo_path, [])
    _save_stack(redo_path, [])
    return state(store, effect_id, theme)