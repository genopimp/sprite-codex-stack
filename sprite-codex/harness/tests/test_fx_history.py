# -*- coding: utf-8 -*-
"""FX3: undo/redo across edits, kept on disk, plus the API routes.

Temp fake game repo only: no generation, no network, no Godot process.
"""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import fx_api  # noqa: E402
import fx_history  # noqa: E402
import fx_spec  # noqa: E402
import fx_store  # noqa: E402
import server  # noqa: E402

SPEC = {
    "schema_version": 1,
    "id": "power.align_strike",
    "name": "Align Strike",
    "seed": True,
    "duration_budget_ms": 200,
    "time_scale": 1.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0,
         "duration_ms": 120, "z": 0, "enabled": True, "mode": "bolt",
         "color": "#e8d9a0", "speed_px_per_s": 640},
        {"id": "hit", "kind": "impact", "start_ms": 120, "duration_ms": 80,
         "z": 0, "enabled": True, "shape": "ring",
         "shape_color": "#e8d9a0", "shape_radius_px": 12},
    ],
}


class FxHistoryTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxhist_test_"))
        self.game = self.tmp / "game"
        fx_dir = self.game / "data" / "themes" / "cancellith" / "fx"
        fx_dir.mkdir(parents=True)
        (fx_dir / "power.align_strike.json").write_text(
            json.dumps(SPEC), encoding="utf-8")
        self.settings = self.tmp / "fx_settings.json"
        self.work_root = self.tmp / "fx_work"
        self.store = self.make_store()
        self.working = self.store.working_path("power.align_strike")

    def make_store(self):
        """A store instance; a second one stands in for a server restart."""
        self.settings.write_text(json.dumps(
            {"game_repo": str(self.game), "theme": "cancellith"}),
            encoding="utf-8")
        return fx_store.FxStore(settings_path=self.settings,
                                work_root=self.work_root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, action, **body):
        body.setdefault("id", "power.align_strike")
        return fx_api.handle(self.store, "POST", "/api/fx/" + action,
                             body=body)

    def get(self, action, **query):
        query.setdefault("id", "power.align_strike")
        return fx_api.handle(self.store, "GET", "/api/fx/" + action,
                             query=query)

    def disk(self):
        return json.loads(self.working.read_text(encoding="utf-8"))

    def open_first(self):
        status, data = self.post("open")
        self.assertEqual(status, 200, data)
        return data

    def names(self, spec):
        return [layer["id"] for layer in spec["layers"]]

    def edit(self, action, **body):
        status, data = self.post(action, **body)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("saved"), data)
        return data


class TestUndoRedoEdits(FxHistoryTestBase):
    def test_field_edit_undo_redo(self):
        self.open_first()
        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#ff0000")
        self.assertEqual(self.disk()["layers"][0]["color"], "#ff0000")
        status, data = self.post("undo")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["direction"], "undo")
        self.assertEqual(data["step"], "field bolt.color")
        self.assertEqual(self.disk()["layers"][0]["color"], "#e8d9a0")
        self.assertEqual(self.names(data["spec"]), ["bolt", "hit"])
        status, data = self.post("redo")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["direction"], "redo")
        self.assertEqual(self.disk()["layers"][0]["color"], "#ff0000")
        # nothing left to redo, and undo is available again
        status, data = self.post("redo")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "nothing to redo")

    def test_structural_edits_undo_redo(self):
        self.open_first()
        self.assertEqual(self.names(self.disk()), ["bolt", "hit"])
        self.edit("layer_add", kind="flash")
        self.assertEqual(len(self.disk()["layers"]), 3)
        self.edit("layer_duplicate", layer_id="bolt")
        self.assertEqual(len(self.disk()["layers"]), 4)
        self.edit("layer_move", layer_id="hit", direction="up")
        self.edit("layer_enabled", layer_id="bolt", enabled=False)
        self.edit("layer_remove", layer_id="hit")
        self.assertEqual(len(self.disk()["layers"]), 3)
        # walk all the way back to the opened spec, one step at a time
        for expected in (4, 4, 4, 3, 2):
            status, data = self.post("undo")
            self.assertEqual(status, 200, data)
            self.assertEqual(len(data["spec"]["layers"]), expected, data)
            self.assertEqual(len(self.disk()["layers"]), expected)
        self.assertEqual(self.names(self.disk()), ["bolt", "hit"])
        self.assertEqual(self.disk()["layers"][0]["color"], "#e8d9a0")
        # and forward again
        for expected in (3, 4, 4, 4, 3):
            status, data = self.post("redo")
            self.assertEqual(status, 200, data)
            self.assertEqual(len(data["spec"]["layers"]), expected, data)
        self.assertEqual(self.names(self.disk()),
                         ["bolt", "bolt_copy", "flash_1"])
        self.assertFalse(self.disk()["layers"][0]["enabled"])

    def test_top_field_edit_is_undoable(self):
        self.open_first()
        self.edit("top_field", field="duration_budget_ms", value=400)
        self.assertEqual(self.disk()["duration_budget_ms"], 400)
        self.edit("top_field", field="name", value="Renamed")
        self.post("undo")  # the rename goes away first
        self.assertEqual(self.disk()["name"], "Align Strike")
        self.assertEqual(self.disk()["duration_budget_ms"], 400)
        self.post("undo")  # then the budget change
        self.assertEqual(self.disk()["duration_budget_ms"], 200)
        self.assertEqual(self.disk()["name"], "Align Strike")

    def test_rejected_edit_records_nothing(self):
        self.open_first()
        status, data = self.post("layer_field", layer_id="bolt",
                                 field="mode", value="warp")
        self.assertEqual(status, 200)
        self.assertFalse(data["saved"])
        status, data = self.get("history")
        self.assertEqual(status, 200)
        self.assertFalse(data["can_undo"])
        self.assertEqual(data["undo_count"], 0)
        # a rejected edit does not swallow an earlier step either
        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#00ff00")
        status, data = self.post("layer_field", layer_id="bolt",
                                 field="mode", value="warp")
        self.assertEqual(status, 200)
        self.assertFalse(data["saved"])
        self.post("undo")
        self.assertEqual(self.disk()["layers"][0]["color"], "#e8d9a0")
        self.assertEqual(self.disk()["layers"][0]["mode"], "bolt")

    def test_save_is_undoable(self):
        self.open_first()
        changed = json.loads(json.dumps(SPEC))
        changed["name"] = "Saved copy"
        status, data = self.post("save", spec=changed)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["saved"])
        self.assertEqual(self.disk()["name"], "Saved copy")
        status, data = self.post("undo")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["step"], "save spec")
        self.assertEqual(self.disk()["name"], "Align Strike")

    def test_new_edit_clears_the_redo_stack(self):
        self.open_first()
        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#ff0000")
        self.post("undo")
        self.assertTrue(self.get("history")[1]["can_redo"])
        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#0000ff")
        self.assertFalse(self.get("history")[1]["can_redo"])
        self.assertEqual(self.disk()["layers"][0]["color"], "#0000ff")

    def test_limit_keeps_at_least_fifty_steps(self):
        self.open_first()
        self.assertGreaterEqual(fx_history.HISTORY_LIMIT,
                                fx_history.MIN_HISTORY_LIMIT)
        for i in range(fx_history.HISTORY_LIMIT + 20):
            self.edit("layer_field", layer_id="bolt", field="color",
                      value="#%06x" % (i & 0xFFFFFF))
        state = self.get("history")[1]
        self.assertEqual(state["undo_count"], fx_history.HISTORY_LIMIT)
        self.assertEqual(state["limit"], fx_history.HISTORY_LIMIT)
        for _ in range(fx_history.HISTORY_LIMIT):
            status, _data = self.post("undo")
            self.assertEqual(status, 200)
        status, data = self.post("undo")
        self.assertEqual(status, 400)  # the oldest steps were dropped
        self.assertEqual(data["error"], "nothing to undo")

    def test_undo_with_nothing_to_undo(self):
        self.open_first()
        status, data = self.post("undo")
        self.assertEqual(status, 400)
        self.assertIn("nothing to undo", data["error"])
        status, data = self.post("redo")
        self.assertEqual(status, 400)

    def test_clear_drops_both_stacks(self):
        self.open_first()
        self.edit("layer_add", kind="flash")
        self.post("undo")
        status, data = self.post("history_clear")
        self.assertEqual(status, 200, data)
        self.assertFalse(data["can_undo"])
        self.assertFalse(data["can_redo"])


class TestHistoryPersistence(FxHistoryTestBase):
    def test_steps_survive_a_restart(self):
        self.open_first()
        self.edit("layer_add", kind="flash")
        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#ff0000")
        self.assertEqual(self.get("history")[1]["undo_count"], 2)
        # a brand new store on the same work root = restarted server
        store2 = self.make_store()
        status, data = fx_api.handle(store2, "GET", "/api/fx/history",
                                     query={"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertEqual(data["undo_count"], 2)
        self.assertTrue(data["can_undo"])
        self.assertEqual(data["undo_labels"][-1], "field bolt.color")
        status, data = fx_api.handle(store2, "POST", "/api/fx/undo",
                                     body={"id": "power.align_strike"})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["step"], "field bolt.color")
        self.assertEqual(self.reloaded(store2)["layers"][0]["color"],
                         "#e8d9a0")
        # and redo works after the restart too
        status, data = fx_api.handle(store2, "POST", "/api/fx/redo",
                                     body={"id": "power.align_strike"})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.reloaded(store2)["layers"][0]["color"],
                         "#ff0000")

    def reloaded(self, store):
        return json.loads(store.working_path("power.align_strike")
                          .read_text(encoding="utf-8"))

    def test_history_files_live_next_to_the_working_copy(self):
        self.open_first()
        self.edit("layer_add", kind="flash")
        hdir = fx_history.history_dir(self.store, "power.align_strike")
        self.assertTrue((hdir / "undo.json").is_file())
        self.assertTrue((hdir / "redo.json").is_file())
        undo = json.loads((hdir / "undo.json").read_text(encoding="utf-8"))
        self.assertEqual(len(undo["steps"]), 1)
        self.assertEqual(undo["steps"][0]["label"], "add flash")
        self.assertEqual(undo["steps"][0]["spec"]["layers"], SPEC["layers"])

    def test_damaged_history_file_is_tolerated(self):
        self.open_first()
        self.edit("layer_add", kind="flash")
        hdir = fx_history.history_dir(self.store, "power.align_strike")
        (hdir / "redo.json").write_text("{ not json", encoding="utf-8")
        state = self.get("history")[1]
        self.assertEqual(state["redo_count"], 0)
        self.assertEqual(state["undo_count"], 1)

    def test_unknown_effect_is_404(self):
        status, data = self.get("history", id="power.nope")
        self.assertEqual(status, 404)


class TestHttpRoutes(FxHistoryTestBase):
    """The new routes over real HTTP (server.py has to whitelist the GETs)."""

    def setUp(self):
        super().setUp()
        self.runs = self.tmp / "runs"
        self.uploads = self.tmp / "uploads"
        self.static = self.tmp / "static"
        self.static.mkdir(parents=True)
        (self.static / "index.html").write_text("<html></html>",
                                                encoding="utf-8")
        self.httpd = server.make_server(
            host="127.0.0.1", port=0, runs_dir=self.runs,
            manager=_FakeManager(self.runs), static_dir=self.static,
            uploads_dir=self.uploads, fx=self.store)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        super().tearDown()

    def request(self, method, path, obj=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"} if obj is not None else {}
        conn.request(method, path,
                     body=None if obj is None else json.dumps(obj),
                     headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        return resp.status, data

    def test_history_and_versions_over_http(self):
        eff = "power.align_strike"
        status, data = self.request("POST", "/api/fx/open", {"id": eff})
        self.assertEqual(status, 200)
        status, data = self.request("POST", "/api/fx/version_save",
                                    {"id": eff, "label": "baseline"})
        self.assertEqual(status, 200, data)
        version = data["version"]
        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#123456")
        status, data = self.request("GET", f"/api/fx/history?id={eff}")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["undo_count"], 1)
        self.assertTrue(data["can_undo"])
        status, data = self.request("GET", f"/api/fx/version_list?id={eff}")
        self.assertEqual(status, 200, data)
        self.assertEqual([v["name"] for v in data["versions"]], [version])
        status, data = self.request("POST", "/api/fx/version_diff",
                                    {"id": eff, "version": version})
        self.assertEqual(status, 200, data)
        self.assertFalse(data["equal"])
        status, data = self.request("POST", "/api/fx/undo", {"id": eff})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.disk()["layers"][0]["color"], "#e8d9a0")


class _FakeManager:
    def __init__(self, runs_dir):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def busy(self):
        return False

    def cancel(self):
        return False


if __name__ == "__main__":
    unittest.main()