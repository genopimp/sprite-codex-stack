# -*- coding: utf-8 -*-
"""FX1/FX2: /api/fx/* routes for the Tuner tab (kept out of server.py).

handle(store, method, path, query, body) -> (status, response dict).
query/body come pre-parsed from server.py; errors map to 400/404.
"""
from __future__ import annotations

import fx_art
import fx_artgen
import fx_canvas
import fx_edit
import fx_export
import fx_frames
import fx_history
import fx_preview
import fx_store
import fx_versions


def _q(query, key):
    if not query:
        return None
    v = query.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    return v


def _id(body, query):
    """Effect id from a POST body or a GET query string."""
    return body.get("id") or _q(query, "id")


def _theme(body, query):
    return _q(query, "theme") or body.get("theme")


def _id_list(body, query):
    """FX7: an explicit effect list, or None for the default selection."""
    ids = body.get("ids")
    if ids is None:
        ids = _q(query, "ids")
    if ids is None:
        single = _id(body, query)
        return [single] if single else None
    if isinstance(ids, str):
        ids = [p for p in ids.split(",") if p.strip()]
    return list(ids) or None


def _flag(body, query, key):
    """A boolean query/body flag ("all", ...)."""
    value = body.get(key)
    if value is None:
        value = _q(query, key)
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no")
    return bool(value)


def _effect(store, body, query):
    """Effect id, rejected with 404 when neither shipped nor working exists."""
    effect_id = _id(body, query)
    theme = _theme(body, query)
    if not (store.working_path(effect_id, theme).is_file()
            or store.shipped_path(effect_id, theme).is_file()):
        raise KeyError(effect_id)
    return effect_id, theme


def _preview(store):
    """The Godot preview runner attached to the store (FX4)."""
    runner = getattr(store, "preview", None)
    if runner is None:
        raise fx_preview.FxPreviewError("preview is unavailable")
    return runner


def handle(store, method: str, path: str, query=None, body=None) -> tuple:
    body = body if isinstance(body, dict) else {}
    if not path.startswith("/api/fx/"):
        return 404, {"error": "not found"}
    action = path[len("/api/fx/"):].strip("/")

    try:
        if method == "GET" and action == "settings":
            return 200, store.settings()
        if method == "POST" and action == "settings":
            return 200, store.save_settings(body)
        if method == "GET" and action == "list":
            return 200, store.list_effects(theme=_q(query, "theme"))
        # -- FX3: undo/redo and saved versions -------------------------
        if method == "GET" and action == "history":
            effect_id, theme = _effect(store, body, query)
            return 200, fx_history.state(store, effect_id, theme)
        if method == "GET" and action == "version_list":
            effect_id, theme = _effect(store, body, query)
            return 200, fx_versions.list_versions(store, effect_id, theme)
        # -- FX4: Godot preview status -----------------------------------
        if method == "GET" and action == "preview_status":
            effect_id, theme = _effect(store, body, query)
            return 200, _preview(store).status(effect_id, theme)
        if method == "GET" and action == "preview_command":
            effect_id, theme = _effect(store, body, query)
            return 200, {"ok": True, "id": effect_id,
                         "command": _preview(store).command(effect_id, theme)}
        # -- FX5: canvas preview data (resolved spec + art URLs) ----------
        if method == "GET" and action == "preview_data":
            effect_id, theme = _effect(store, body, query)
            return 200, fx_canvas.preview_data(store, effect_id, theme)
        # -- FX6: art slots, generation jobs and pickable assets ----------
        if method == "GET" and action == "art_slots":
            effect_id, theme = _effect(store, body, query)
            return 200, fx_art.slots(store, effect_id, theme)
        if method == "GET" and action == "art_jobs":
            return 200, store.artgen.status(effect_id=_id(body, query),
                                            art_id=_q(query, "art"))
        if method == "GET" and action == "art_assets":
            return 200, fx_art.list_assets(store, theme=_theme(body, query))
        # -- FX7: export into the game theme pack ------------------------
        if method == "GET" and action == "export_plan":
            return 200, fx_export.plan_export(
                store, _id_list(body, query), theme=_theme(body, query),
                all_effects=_flag(body, query, "all"))
        if method == "GET" and action == "bindings":
            return 200, fx_export.bindings_view(store, theme=_theme(body, query))
        if method == "POST":
            # -- FX7: export and binding --------------------------------
            if action == "export":
                return 200, fx_export.export(
                    store, _id_list(body, query), theme=_theme(body, query),
                    all_effects=_flag(body, query, "all"),
                    backup=body.get("backup", True) is not False)
            if action == "bind_set":
                return 200, fx_export.set_binding(
                    store, body.get("kind"), body.get("source"),
                    body.get("effect"), theme=_theme(body, query),
                    dry_run=bool(body.get("dry_run")))
            if action == "bind_clear":
                return 200, fx_export.clear_binding(
                    store, body.get("kind"), body.get("source"),
                    theme=_theme(body, query),
                    dry_run=bool(body.get("dry_run")))
            # -- FX6: art pieces for effects ---------------------------
            if action == "art_generate":
                effect_id, theme = _effect(store, body, query)
                return 200, store.artgen.start(
                    effect_id, body.get("art"), theme=theme,
                    prompt=body.get("prompt"), seed=body.get("seed"),
                    attempts=body.get("attempts"))
            if action == "art_assign":
                effect_id, theme = _effect(store, body, query)
                return 200, fx_art.assign_art(
                    store, effect_id, body.get("art"), theme=theme,
                    src_path=body.get("path"), prompt=body.get("prompt"))
            if action == "art_pick":
                effect_id, theme = _effect(store, body, query)
                return 200, fx_art.assign_from_ref(
                    store, effect_id, body.get("art"), body.get("asset"),
                    theme=theme, prompt=body.get("prompt"))
            if action == "art_clear":
                effect_id, theme = _effect(store, body, query)
                return 200, fx_art.clear_art(
                    store, effect_id, body.get("art"), theme=theme)
            if action == "frames_build":
                effect_id, theme = _effect(store, body, query)
                return 200, fx_frames.build(
                    store, effect_id, body.get("art"), body.get("kind"),
                    count=body.get("frames", body.get("count", 8)),
                    size=body.get("size", fx_frames.DEFAULT_FRAME_SIZE),
                    cols=body.get("cols"), params=body.get("params"),
                    theme=theme)
            # -- FX4: launch, reuse, stop and reload the Godot preview ----
            if action == "preview_start":
                effect_id, theme = _effect(store, body, query)
                return 200, _preview(store).start(effect_id, theme)
            if action == "preview_stop":
                effect_id, theme = _effect(store, body, query)
                return 200, _preview(store).stop(effect_id, theme)
            if action == "preview_reload":
                effect_id, theme = _effect(store, body, query)
                return 200, _preview(store).reload(effect_id, theme)
            if action == "preview_build":
                # only ever runs because a button asked for it
                return 200, _preview(store).build()
            if action == "open":
                return 200, store.open_effect(body.get("id"),
                                              theme=body.get("theme"))
            if action == "create":
                return 200, store.create_effect(
                    body.get("id"), theme=body.get("theme"),
                    name=body.get("name"))
            if action == "duplicate":
                return 200, store.duplicate_effect(
                    body.get("id"), body.get("new_id"),
                    theme=body.get("theme"))
            if action == "reset":
                return 200, store.reset_effect(body.get("id"),
                                               theme=body.get("theme"))
            if action == "save":
                return 200, store.save_effect(body.get("id"), body.get("spec"),
                                              theme=body.get("theme"))
            # -- FX2: full layer editor ------------------------------
            if action == "layer_add":
                return 200, fx_edit.add_layer(
                    store, body.get("id"), body.get("kind"),
                    layer=body.get("layer"), theme=body.get("theme"))
            if action == "layer_remove":
                return 200, fx_edit.remove_layer(
                    store, body.get("id"), body.get("layer_id"),
                    theme=body.get("theme"))
            if action == "layer_duplicate":
                return 200, fx_edit.duplicate_layer(
                    store, body.get("id"), body.get("layer_id"),
                    theme=body.get("theme"))
            if action == "layer_move":
                return 200, fx_edit.move_layer(
                    store, body.get("id"), body.get("layer_id"),
                    direction=body.get("direction"), index=body.get("index"),
                    theme=body.get("theme"))
            if action == "layer_enabled":
                return 200, fx_edit.set_layer_enabled(
                    store, body.get("id"), body.get("layer_id"),
                    body.get("enabled"), theme=body.get("theme"))
            if action == "layer_field":
                return 200, fx_edit.set_layer_field(
                    store, body.get("id"), body.get("layer_id"),
                    body.get("field"), body.get("value"),
                    theme=body.get("theme"))
            if action == "top_field":
                return 200, fx_edit.set_top_field(
                    store, body.get("id"), body.get("field"),
                    body.get("value"), theme=body.get("theme"))
            # -- FX3: undo/redo and saved versions ---------------------
            if action == "undo":
                effect_id, theme = _effect(store, body, {})
                return 200, fx_history.undo(store, effect_id, theme)
            if action == "redo":
                effect_id, theme = _effect(store, body, {})
                return 200, fx_history.redo(store, effect_id, theme)
            if action == "history_clear":
                effect_id, theme = _effect(store, body, {})
                return 200, fx_history.clear(store, effect_id, theme)
            if action == "version_save":
                return 200, fx_versions.save_version(
                    store, body.get("id"), theme=body.get("theme"),
                    label=body.get("label"))
            if action == "version_list":
                return 200, fx_versions.list_versions(
                    store, body.get("id"), theme=body.get("theme"))
            if action == "version_restore":
                return 200, fx_versions.restore_version(
                    store, body.get("id"), theme=body.get("theme"),
                    version=body.get("version"), label=body.get("label"))
            if action == "version_diff":
                return 200, fx_versions.diff_versions(
                    store, body.get("id"), theme=body.get("theme"),
                    version=body.get("version"), label=body.get("label"))
        return 404, {"error": "not found"}
    except KeyError as exc:
        eff_id = exc.args[0] if exc.args else body.get("id")
        return 404, {"error": f"unknown effect '{eff_id}'"}
    except fx_history.FxHistoryError as exc:
        return 400, {"error": str(exc)}
    except fx_preview.FxPreviewError as exc:
        return 400, {"error": str(exc)}
    except fx_art.FxArtError as exc:
        return 400, {"error": str(exc)}
    except fx_artgen.FxArtGenError as exc:
        return 400, {"error": str(exc)}
    except fx_export.FxExportError as exc:
        return 400, {"error": str(exc)}
    except fx_store.FxStoreError as exc:
        return 400, {"error": str(exc)}
    except fx_store.fx_spec.FxSpecError as exc:
        return 400, {"error": f"invalid spec: {exc}"}