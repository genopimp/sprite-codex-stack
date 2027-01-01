# -*- coding: utf-8 -*-
"""FX1/FX2: /api/fx/* routes for the Tuner tab (kept out of server.py).

handle(store, method, path, query, body) -> (status, response dict).
query/body come pre-parsed from server.py; errors map to 400/404.
"""
from __future__ import annotations

import fx_edit
import fx_store


def _q(query, key):
    if not query:
        return None
    v = query.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    return v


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
        if method == "POST":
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
        return 404, {"error": "not found"}
    except KeyError as exc:
        eff_id = exc.args[0] if exc.args else body.get("id")
        return 404, {"error": f"unknown effect '{eff_id}'"}
    except fx_store.FxStoreError as exc:
        return 400, {"error": str(exc)}
    except fx_store.fx_spec.FxSpecError as exc:
        return 400, {"error": f"invalid spec: {exc}"}