# -*- coding: utf-8 -*-
"""SH2 tests: run a chosen subset of entries from a file.

runner.select_entries keeps only the requested ids in file order and lists
unknown ids in a ValueError. POST /api/start accepts optional ids, returns
400 for unknown ids, treats an empty list as all entries, and forwards the
subset to the manager. GET /api/inspect returns the per-entry list the UI
picker uses.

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

import manifest_builder  # noqa: E402
import parser  # noqa: E402
import runner  # noqa: E402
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
        rid = f"20990404_00000{self._n}"
        (self.runs_dir / rid).mkdir(parents=True, exist_ok=True)
        self.state = {"run_id": rid, "stage": "preparing_prompts",
                      "source": source, "variants": variants, "size": list(size),
                      "entry_ids": entry_ids}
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


class TestSelectEntries(unittest.TestCase):
    ENTRIES = [
        {"id": "moss_tile", "name": "Moss Tile"},
        {"id": "rock_object", "name": "Rock Object"},
        {"id": "snow_tile", "name": "Snow Tile"},
        {"id": "cloud_frame", "name": "Cloud Frame"},
    ]

    def test_subset_filtering(self):
        out = runner.select_entries(self.ENTRIES, ["moss_tile", "snow_tile"])
        self.assertEqual([e["id"] for e in out], ["moss_tile", "snow_tile"])

    def test_order_follows_file_not_id_list(self):
        # ids requested out of file order -> result stays in file order
        out = runner.select_entries(self.ENTRIES, ["snow_tile", "moss_tile"])
        self.assertEqual([e["id"] for e in out], ["moss_tile", "snow_tile"])

    def test_no_ids_means_all(self):
        self.assertEqual(runner.select_entries(self.ENTRIES, None), self.ENTRIES)
        self.assertEqual(runner.select_entries(self.ENTRIES, []), self.ENTRIES)
        self.assertEqual(
            [e["id"] for e in runner.select_entries(self.ENTRIES, ["", "  "])],
            [e["id"] for e in self.ENTRIES])

    def test_unknown_ids_raise_and_are_listed(self):
        with self.assertRaises(ValueError) as ctx:
            runner.select_entries(self.ENTRIES, ["moss_tile", "ghost_tile", "phantom"])
        msg = str(ctx.exception)
        self.assertIn("ghost_tile", msg)
        self.assertIn("phantom", msg)
        self.assertNotIn("moss_tile", msg)  # known ids are not reported

    def test_duplicate_ids_not_repeated(self):
        out = runner.select_entries(self.ENTRIES, ["moss_tile", "moss_tile"])
        self.assertEqual([e["id"] for e in out], ["moss_tile"])

    def test_input_entries_not_mutated(self):
        runner.select_entries(self.ENTRIES, ["rock_object"])
        self.assertEqual(len(self.ENTRIES), 4)


class TestSubsetEntriesManifest(unittest.TestCase):
    """Acceptance: unselected entries are absent from entries.json and the
    manifest when the subset is applied by the pipeline helper."""

    def test_manifest_only_contains_subset(self):
        tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh2_manifest_"))
        try:
            src = tmp / "batch.json"
            src.write_text(json.dumps([
                {"id": "tile_a", "name": "Tile A", "description": "a tile"},
                {"id": "obj_b", "name": "Object B", "description": "an object"},
                {"id": "tile_c", "name": "Tile C", "description": "another tile"},
            ]), encoding="utf-8")
            entries = parser.load_and_normalize(src)
            selected = runner.select_entries(entries, ["tile_c", "tile_a"])
            # this is exactly what the runner does before writing files
            entries_path = tmp / "entries.json"
            entries_path.write_text(json.dumps(selected), encoding="utf-8")
            manifest = manifest_builder.build_manifest(
                selected, size=(64, 64), variants=2, generator="sdxl")
            ids = [item["id"] for item in manifest["items"]]
            # one manifest item per selected entry, in file order
            self.assertEqual(ids, ["tile_a", "tile_c"])
            self.assertNotIn("obj_b", ids)
            self.assertEqual(len(json.loads(entries_path.read_text())), 2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestSubsetServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh2_test_"))
        cls.runs = cls.tmp / "runs"
        cls.uploads = cls.tmp / "uploads"
        cls.static = cls.tmp / "static"
        cls.static.mkdir(parents=True, exist_ok=True)
        (cls.static / "index.html").write_text(
            "<html><body>sh2 test page</body></html>", encoding="utf-8")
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

    def post_json(self, path, obj):
        return self.request(
            "POST", path, body=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"})

    def write_source(self, name, entries):
        p = self.src / name
        p.write_text(json.dumps(entries), encoding="utf-8")
        return p

    def make_batch(self, name="batch.json"):
        return self.write_source(name, [
            {"name": "Moss Tile", "description": "mossy ground tile",
             "prompt_preoptimized": True, "batch_group": "terrain",
             "render_mode": "opaque_full_bleed_tile", "size": [64, 64]},
            {"name": "Rock Object", "description": "a chunk of rock",
             "prompt_preoptimized": True, "batch_group": "object",
             "render_mode": "transparent_cutout", "size": [64, 64]},
            {"name": "Snow Tile", "description": "snowy ground tile",
             "prompt_preoptimized": True, "batch_group": "terrain",
             "render_mode": "opaque_full_bleed_tile", "size": [64, 64]},
        ])

    # -- ids validation ----------------------------------------------------
    def test_subset_ids_forwarded_to_manager(self):
        p = self.make_batch()
        status, data = self.post_json(
            "/api/start", {"source": str(p), "ids": ["moss_tile", "snow_tile"]})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["entry_ids"], ["moss_tile", "snow_tile"])
        self.assertEqual(data["entry_count"], 2)
        self.assertEqual(self.manager.started[-1]["entry_ids"],
                         ["moss_tile", "snow_tile"])
        self.post_json("/api/cancel", {})

    def test_unknown_ids_400_lists_them(self):
        p = self.make_batch()
        status, data = self.post_json(
            "/api/start", {"source": str(p),
                           "ids": ["moss_tile", "ghost_tile", "phantom"]})
        self.assertEqual(status, 400)
        self.assertIn("ghost_tile", data["error"])
        self.assertIn("phantom", data["error"])
        self.assertEqual(self.manager.started, [])  # nothing started

    def test_ids_not_a_list_400(self):
        p = self.make_batch()
        status, data = self.post_json("/api/start", {"source": str(p), "ids": "moss_tile"})
        self.assertEqual(status, 400)
        self.assertEqual(self.manager.started, [])

    def test_empty_ids_means_all(self):
        p = self.make_batch()
        status, data = self.post_json("/api/start", {"source": str(p), "ids": []})
        self.assertEqual(status, 200, data)
        self.assertIsNone(data["entry_ids"])
        self.assertIsNone(self.manager.started[-1]["entry_ids"])
        self.post_json("/api/cancel", {})

    def test_no_ids_means_all(self):
        p = self.make_batch()
        status, data = self.post_json("/api/start", {"source": str(p)})
        self.assertEqual(status, 200, data)
        self.assertIsNone(data["entry_ids"])
        self.assertIsNone(self.manager.started[-1]["entry_ids"])
        self.post_json("/api/cancel", {})

    def test_subset_ids_with_explicit_rewrite(self):
        p = self.make_batch()
        status, data = self.post_json(
            "/api/start", {"source": str(p), "ids": ["rock_object"], "rewrite": True})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["rewrite"])
        self.assertEqual(self.manager.started[-1]["entry_ids"], ["rock_object"])
        self.post_json("/api/cancel", {})

    def test_rewrite_default_uses_selected_subset(self):
        # a mixed file, but the user selects only the plain entry ->
        # default rewrite turns on for the subset
        p = self.write_source("mixed_subset.json", [
            {"name": "Tile A", "description": "tile a", "prompt_preoptimized": True},
            {"name": "Plain One", "description": "just a description"},
        ])
        status, data = self.post_json("/api/start", {"source": str(p), "ids": ["plain_one"]})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["rewrite"])
        self.post_json("/api/cancel", {})

    # -- inspect entry list -------------------------------------------------
    def test_inspect_returns_entry_list(self):
        p = self.make_batch()
        status, data = self.request("GET", f"/api/inspect?source={p}")
        self.assertEqual(status, 200, data)
        entries = data["entries"]
        self.assertEqual([e["id"] for e in entries],
                         ["moss_tile", "rock_object", "snow_tile"])
        self.assertEqual(entries[0]["name"], "Moss Tile")
        self.assertEqual(entries[0]["batch_group"], "terrain")
        self.assertEqual(entries[0]["render_mode"], "opaque_full_bleed_tile")
        self.assertEqual(entries[1]["render_mode"], "transparent_cutout")


if __name__ == "__main__":
    unittest.main()