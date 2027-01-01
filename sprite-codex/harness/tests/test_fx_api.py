# -*- coding: utf-8 -*-
"""FX1: /api/fx/* endpoint tests against a temp fake game repo.

Uses an ephemeral port and a FakeManager; no generation, no network,
no Godot process.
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

import fx_store  # noqa: E402
import server  # noqa: E402

SPEC_A = {
    "schema_version": 1,
    "id": "power.align_strike",
    "name": "Align Strike",
    "seed": True,
    "duration_budget_ms": 200,
    "time_scale": 1.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0, "duration_ms": 120,
         "mode": "bolt", "color": "#e8d9a0", "speed_px_per_s": 640},
        {"id": "hit", "kind": "impact", "start_ms": 120, "duration_ms": 80,
         "shape": "ring", "shape_color": "#e8d9a0", "shape_radius_px": 12},
    ],
}


class FakeManager:
    def __init__(self, runs_dir: Path):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.state = {"run_id": None, "stage": "idle"}

    def busy(self):
        return False

    def cancel(self):
        return False


class FxApiTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fxapi_test_"))
        cls.game = cls.tmp / "game"
        cls.fx_dir = cls.game / "data" / "themes" / "cancellith" / "fx"
        cls.fx_dir.mkdir(parents=True)
        (cls.fx_dir / "power.align_strike.json").write_text(
            json.dumps(SPEC_A), encoding="utf-8")
        runs = cls.tmp / "runs"
        uploads = cls.tmp / "uploads"
        static = cls.tmp / "static"
        static.mkdir(parents=True)
        (static / "index.html").write_text("<html></html>", encoding="utf-8")
        settings = cls.tmp / "fx_settings.json"
        settings.write_text(json.dumps(
            {"game_repo": str(cls.game), "theme": "cancellith"}),
            encoding="utf-8")
        cls.store = fx_store.FxStore(settings_path=settings,
                                     work_root=cls.tmp / "fx_work")
        cls.httpd = server.make_server(
            host="127.0.0.1", port=0, runs_dir=runs,
            manager=FakeManager(runs), static_dir=static,
            uploads_dir=uploads, fx=cls.store)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def get_json(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, json.loads(data.decode("utf-8"))

    def post_json(self, path, obj):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", path, body=json.dumps(obj).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, json.loads(data.decode("utf-8"))


class TestFxEndpoints(FxApiTestBase):
    def test_settings(self):
        status, data = self.get_json("/api/fx/settings")
        self.assertEqual(status, 200)
        self.assertEqual(data["game_repo"], str(self.game))
        self.assertEqual(data["theme"], "cancellith")
        self.assertIn("godot_exe", data)

    def test_list_open_save_cycle(self):
        status, data = self.get_json("/api/fx/list")
        self.assertEqual(status, 200)
        ids = [e["id"] for e in data["effects"]]
        self.assertIn("power.align_strike", ids)
        entry = next(e for e in data["effects"]
                     if e["id"] == "power.align_strike")
        self.assertTrue(entry["shipped"])
        status, data = self.post_json("/api/fx/open",
                                      {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["spec"]["name"], "Align Strike")
        self.assertTrue(data["validation"]["valid"])
        edited = json.loads(json.dumps(SPEC_A))
        edited["name"] = "Via API"
        status, data = self.post_json("/api/fx/save",
                                      {"id": "power.align_strike",
                                       "spec": edited})
        self.assertEqual(status, 200)
        self.assertTrue(data["saved"])
        status, data = self.post_json("/api/fx/open",
                                      {"id": "power.align_strike"})
        self.assertEqual(data["spec"]["name"], "Via API")

    def test_save_invalid_returns_errors(self):
        bad = json.loads(json.dumps(SPEC_A))
        bad["schema_version"] = 7
        status, data = self.post_json("/api/fx/save",
                                      {"id": "power.align_strike",
                                       "spec": bad})
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertTrue(data["errors"])

    def test_create_duplicate_reset(self):
        status, data = self.post_json(
            "/api/fx/create", {"id": "demo.api_one", "name": "Api One"})
        self.assertEqual(status, 200)
        self.assertEqual(data["spec"]["id"], "demo.api_one")
        status, data = self.post_json(
            "/api/fx/duplicate", {"id": "demo.api_one",
                                  "new_id": "demo.api_two"})
        self.assertEqual(status, 200)
        self.assertEqual(data["spec"]["id"], "demo.api_two")
        self.assertEqual(data["spec"]["layers"], [])
        # open first so the first_open snapshot exists, then reset
        status, data = self.post_json("/api/fx/open",
                                      {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        status, data = self.post_json("/api/fx/reset",
                                      {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertEqual(data["reset_origin"], "first_open")
        self.assertEqual(data["spec"]["name"], "Align Strike")

    def test_unknown_and_invalid(self):
        status, data = self.post_json("/api/fx/open", {"id": "power.nope"})
        self.assertEqual(status, 404)
        self.assertIn("error", data)
        status, data = self.post_json("/api/fx/open", {"id": "../evil"})
        self.assertEqual(status, 400)
        status, data = self.get_json("/api/fx/nothing")
        self.assertEqual(status, 404)

    def test_health_still_ok(self):
        status, data = self.get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")


if __name__ == "__main__":
    unittest.main()