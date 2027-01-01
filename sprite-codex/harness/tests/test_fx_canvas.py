# -*- coding: utf-8 -*-
"""FX5: canvas preview data endpoint tests against a temp fake game repo.

Uses an ephemeral port and a FakeManager; no generation, no network,
no Godot process. The required check: the preview data endpoint returns
the resolved spec with art URLs.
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

import fx_canvas  # noqa: E402
import fx_store  # noqa: E402
import server  # noqa: E402

SPEC = {
    "schema_version": 1,
    "id": "power.align_strike",
    "name": "Align Strike",
    "seed": True,
    "duration_budget_ms": 200,
    "time_scale": 2.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0, "duration_ms": 120,
         "mode": "sprite", "sprite_art": "fx.bolt", "easing": "ease_out",
         "arc_height_px": 40},
        {"id": "trail", "kind": "trail", "start_ms": 0, "duration_ms": 120,
         "mode": "particles"},
        {"id": "hit", "kind": "impact", "start_ms": 120, "duration_ms": 80,
         "flipbook_art": "fx.burst", "frame_count": 4},
        {"id": "scorch", "kind": "residue", "start_ms": 120, "duration_ms": 10,
         "art": "fx.scorch_missing"},
    ],
}

# a real 1x1 transparent PNG
PNG_BYTES = (b"\x89PNG\r\n\x1a\n" + b"\x00" * 40)


class FakeManager:
    def __init__(self, runs_dir: Path):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.state = {"run_id": None, "stage": "idle"}

    def busy(self):
        return False

    def cancel(self):
        return False


class FxCanvasTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="fxcanvas_test_"))
        cls.game = cls.tmp / "game"
        cls.fx_dir = cls.game / "data" / "themes" / "cancellith" / "fx"
        cls.fx_dir.mkdir(parents=True)
        (cls.fx_dir / "power.align_strike.json").write_text(
            json.dumps(SPEC), encoding="utf-8")
        # theme pack art: only the burst flipbook ships with the theme
        theme_art = cls.fx_dir / "art"
        theme_art.mkdir()
        (theme_art / "fx.burst.png").write_bytes(PNG_BYTES)
        runs = cls.tmp / "runs"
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
            uploads_dir=cls.tmp / "uploads", fx=cls.store)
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

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path)
        resp = conn.getresponse()
        data = resp.read()
        ctype = resp.getheader("Content-Type")
        conn.close()
        return resp.status, data, ctype

    def get_json(self, path):
        status, data, _ = self.get(path)
        return status, json.loads(data.decode("utf-8"))


class TestCanvasPreviewData(FxCanvasTestBase):
    def test_preview_data_resolves_spec_and_art_urls(self):
        status, data = self.get_json(
            "/api/fx/preview_data?id=power.align_strike")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["spec"]["name"], "Align Strike")
        self.assertEqual(data["time_scale"], 2.0)
        # timeline: latest layer end (120 + 80) beats the 200 ms budget
        self.assertEqual(data["duration_ms"], 200.0)
        art = data["art"]
        # every referenced art id appears; resolvable ones get a URL
        self.assertEqual(sorted(art), sorted(["fx.bolt", "fx.burst",
                                              "fx.scorch_missing"]))
        self.assertEqual(art["fx.burst"],
                         "/api/fx/art?id=power.align_strike"
                         "&theme=cancellith&art=fx.burst")
        # no PNG chosen for this art id: null, the canvas falls back
        self.assertIsNone(art["fx.scorch_missing"])

    def test_preview_data_unknown_effect(self):
        status, data = self.get_json("/api/fx/preview_data?id=nope.missing")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_art_endpoint_serves_theme_png(self):
        status, data, ctype = self.get(
            "/api/fx/art?id=power.align_strike&theme=cancellith"
            "&art=fx.burst")
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "image/png")
        self.assertEqual(data, PNG_BYTES)

    def test_art_endpoint_404_when_missing(self):
        status, data, _ = self.get(
            "/api/fx/art?id=power.align_strike&theme=cancellith"
            "&art=fx.nothere")
        self.assertEqual(status, 404)

    def test_working_art_wins_over_theme_art(self):
        # a PNG chosen into the working art folder takes priority
        work_art = self.store.work_dir("power.align_strike") / "art"
        work_art.mkdir(parents=True, exist_ok=True)
        (work_art / "fx.burst.png").write_bytes(b"\x89PNG\r\n\x1a\nWORKING")
        try:
            p = fx_canvas.resolve_art_file(self.store, "power.align_strike",
                                           "fx.burst")
            self.assertEqual(p, work_art / "fx.burst.png")
            status, data = self.get_json(
                "/api/fx/preview_data?id=power.align_strike")
            self.assertEqual(status, 200)
            self.assertIsNotNone(data["art"]["fx.burst"])
        finally:
            (work_art / "fx.burst.png").unlink()

    def test_resolve_art_file_rejects_bad_ids(self):
        self.assertIsNone(fx_canvas.resolve_art_file(
            self.store, "power.align_strike", "../secret"))
        self.assertIsNone(fx_canvas.resolve_art_file(
            self.store, "power.align_strike", ""))

    def test_timeline_and_art_collection(self):
        self.assertEqual(fx_canvas.timeline_ms(SPEC), 200.0)
        self.assertEqual(fx_canvas.collect_art_ids(SPEC),
                         ["fx.bolt", "fx.burst",
                          "fx.scorch_missing"])
        # a shake layer references no art
        self.assertEqual(fx_canvas.collect_art_ids(
            {"layers": [{"kind": "shake", "id": "s"}]}), [])


if __name__ == "__main__":
    unittest.main()
