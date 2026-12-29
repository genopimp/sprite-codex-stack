# -*- coding: utf-8 -*-
"""SH1 tests: prompt rewrite switch for file starts.

GET /api/inspect?source=... counts entries, pre-optimized prompts and
render modes. POST /api/start defaults rewrite off only when every entry
already has a pre-optimized prompt; an explicit rewrite value wins.

Uses FakeManager so nothing is ever rendered.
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

import server  # noqa: E402


class FakeManager:
    """Drop-in for runner.RunManager that records calls instead of running."""

    def __init__(self, runs_dir: Path):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._busy = False
        self._n = 0
        self.started = []
        self.state = {"run_id": None, "stage": "idle"}

    def busy(self):
        return self._busy

    def start(self, source, variants=2, size=(64, 64), rewrite=True,
              llm_target="local", llm_url=None, generator=None, entry_ids=None,
              notify=False):
        if self._busy:
            raise RuntimeError("a run is already in progress")
        self._n += 1
        rid = f"20990303_00000{self._n}"
        (self.runs_dir / rid).mkdir(parents=True, exist_ok=True)
        self.state = {"run_id": rid, "stage": "preparing_prompts",
                      "source": source, "variants": variants, "size": list(size)}
        (self.runs_dir / rid / "state.json").write_text(
            json.dumps(self.state), encoding="utf-8")
        self.started.append({"source": source, "variants": variants,
                             "size": tuple(size), "rewrite": rewrite,
                             "llm_target": llm_target, "llm_url": llm_url,
                             "entry_ids": entry_ids, "notify": notify})
        self._busy = True
        return rid

    def cancel(self):
        if not self._busy:
            return False
        self._busy = False
        return True


class SH1TestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh1_test_"))
        cls.runs = cls.tmp / "runs"
        cls.uploads = cls.tmp / "uploads"
        cls.static = cls.tmp / "static"
        cls.static.mkdir(parents=True, exist_ok=True)
        (cls.static / "index.html").write_text(
            "<html><body>sh1 test page</body></html>", encoding="utf-8")
        cls.manager = FakeManager(cls.runs)
        cls.httpd = server.make_server(
            host="127.0.0.1", port=0, runs_dir=cls.runs, manager=cls.manager,
            static_dir=cls.static, uploads_dir=cls.uploads)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.src = self.tmp / "sources"
        self.src.mkdir(exist_ok=True)
        self.manager.started.clear()
        self.manager.cancel()  # ensure idle

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        conn.close()
        return status, json.loads(data.decode("utf-8")) if data else None

    def get_json(self, path):
        return self.request("GET", path)

    def post_json(self, path, obj):
        return self.request(
            "POST", path, body=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"})

    def write_source(self, name, entries):
        p = self.src / name
        p.write_text(json.dumps(entries), encoding="utf-8")
        return p

    def cancel_run(self):
        self.post_json("/api/cancel", {})


class TestInspectEndpoint(SH1TestBase):
    def test_counts_preoptimized_and_render_modes(self):
        entries = [
            {"name": "Moss Tile", "description": "mossy ground tile",
             "prompt_preoptimized": True,
             "render_mode": "opaque_full_bleed_tile", "size": [64, 64]},
            {"name": "Snow Tile", "description": "snowy ground tile",
             "prompt_preoptimized": True,
             "render_mode": "opaque_full_bleed_tile", "size": [64, 64]},
            {"name": "Rock Object", "description": "a chunk of rock",
             "render_mode": "transparent_cutout", "size": [64, 64]},
            {"name": "Plain Sprite", "description": "a small critter"},
        ]
        p = self.write_source("mixed.json", entries)
        status, data = self.get_json(f"/api/inspect?source={p}")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["entry_count"], 4)
        self.assertEqual(data["preoptimized_count"], 2)
        self.assertFalse(data["all_preoptimized"])
        self.assertTrue(data["default_rewrite"])
        self.assertEqual(data["render_mode_counts"],
                         {"opaque_full_bleed_tile": 2, "transparent_cutout": 1})

    def test_all_preoptimized(self):
        entries = [
            {"name": f"Tile {i}", "description": f"tile number {i}",
             "prompt_preoptimized": True,
             "render_mode": "opaque_full_bleed_tile", "size": [64, 64]}
            for i in range(3)
        ]
        p = self.write_source("tiles.json", entries)
        status, data = self.get_json(f"/api/inspect?source={p}")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["entry_count"], 3)
        self.assertEqual(data["preoptimized_count"], 3)
        self.assertTrue(data["all_preoptimized"])
        self.assertFalse(data["default_rewrite"])

    def test_inspect_missing_source_400(self):
        status, data = self.get_json(
            f"/api/inspect?source={self.tmp / 'nope.json'}")
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_inspect_never_500_on_bad_file(self):
        p = self.src / "broken.json"
        p.write_text('{"concepts": [ this is not json', encoding="utf-8")
        status, data = self.get_json(f"/api/inspect?source={p}")
        # the flexible parser may fall back to text parsing, so either a
        # parse result or a clean 400 is fine; never a server error.
        self.assertIn(status, (200, 400))
        if status == 400:
            self.assertIn("error", data)


class TestStartRewriteDefault(SH1TestBase):
    def test_omitted_rewrite_off_when_all_preoptimized(self):
        entries = [
            {"name": "Tile A", "description": "tile a",
             "prompt_preoptimized": True,
             "render_mode": "opaque_full_bleed_tile"},
            {"name": "Tile B", "description": "tile b",
             "prompt_preoptimized": True,
             "render_mode": "opaque_full_bleed_tile"},
        ]
        p = self.write_source("pre.json", entries)
        status, data = self.post_json("/api/start", {"source": str(p)})
        self.assertEqual(status, 200, data)
        self.assertFalse(data["rewrite"])
        self.assertFalse(self.manager.started[-1]["rewrite"])
        self.cancel_run()

    def test_omitted_rewrite_on_when_some_not_preoptimized(self):
        entries = [
            {"name": "Tile A", "description": "tile a",
             "prompt_preoptimized": True},
            {"name": "Plain One", "description": "just a description"},
        ]
        p = self.write_source("mix.json", entries)
        status, data = self.post_json("/api/start", {"source": str(p)})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["rewrite"])
        self.assertTrue(self.manager.started[-1]["rewrite"])
        self.cancel_run()

    def test_omitted_rewrite_on_for_plain_file(self):
        p = self.write_source("plain.json", [
            {"name": "Sprite One", "description": "a plain sprite"},
        ])
        status, data = self.post_json("/api/start", {"source": str(p)})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["rewrite"])
        self.assertTrue(self.manager.started[-1]["rewrite"])
        self.cancel_run()

    def test_explicit_true_wins_over_preoptimized(self):
        entries = [{"name": "Tile A", "description": "tile a",
                    "prompt_preoptimized": True}]
        p = self.write_source("pre2.json", entries)
        status, data = self.post_json(
            "/api/start", {"source": str(p), "rewrite": True})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["rewrite"])
        self.assertTrue(self.manager.started[-1]["rewrite"])
        self.cancel_run()

    def test_explicit_false_wins_over_plain(self):
        p = self.write_source("plain2.json", [
            {"name": "Sprite One", "description": "a plain sprite"},
        ])
        status, data = self.post_json(
            "/api/start", {"source": str(p), "rewrite": False})
        self.assertEqual(status, 200, data)
        self.assertFalse(data["rewrite"])
        self.assertFalse(self.manager.started[-1]["rewrite"])
        self.cancel_run()


if __name__ == "__main__":
    unittest.main()