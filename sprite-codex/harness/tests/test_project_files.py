# -*- coding: utf-8 -*-
"""Project home folder and JSON source picker tests."""
from __future__ import annotations

import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import project_files
import server


class FakeManager:
    def __init__(self, runs):
        self.runs_dir = runs
        self.started = []

    def busy(self):
        return False

    def start(self, source, **kwargs):
        self.started.append(source)
        return "20990101_000000"


def entries(n=1):
    return [{"name": f"Sprite {i}", "description": f"A small creature number {i}"} for i in range(n)]


class ProjectPickerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_project_"))
        self.root = self.tmp / "project"
        self.root.mkdir()
        self.config = self.tmp / "config" / "harness_config.json"
        self.patch = mock.patch.object(project_files, "CONFIG_PATH", self.config)
        self.patch.start()
        self.manager = FakeManager(self.tmp / "runs")
        self.httpd = server.make_server(
            host="127.0.0.1", port=0, runs_dir=self.tmp / "runs",
            manager=self.manager, static_dir=HARNESS / "static",
            uploads_dir=self.tmp / "uploads")
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            p.write_text(data, encoding="utf-8")
        else:
            p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw.decode()) if raw else None

    def select_root(self):
        status, data = self.req("POST", "/api/project", {"project_home": str(self.root)})
        self.assertEqual(status, 200, data)
        return data

    def files(self):
        status, data = self.req("GET", "/api/project/files")
        self.assertEqual(status, 200, data)
        return {f["relative_path"]: f for f in data["files"]}

    def test_no_default_folder(self):
        status, data = self.req("GET", "/api/project")
        self.assertEqual(status, 200)
        self.assertIsNone(data["project_home"])
        status, data = self.req("GET", "/api/project/files")
        self.assertEqual(status, 200)
        self.assertEqual(data["files"], [])
        self.assertFalse(self.config.exists())

    def test_save_persist_and_clear(self):
        self.select_root()
        self.assertEqual(json.loads(self.config.read_text())["project_home"], str(self.root.resolve()))
        status, data = self.req("GET", "/api/project")
        self.assertEqual(data["project_home"], str(self.root.resolve()))
        self.assertTrue(data["exists"])
        self.assertEqual(project_files.get_config()["project_home"], str(self.root.resolve()))
        status, data = self.req("POST", "/api/project", {"project_home": None})
        self.assertEqual(status, 200)
        self.assertIsNone(data["project_home"])

    def test_reject_invalid_folder_keeps_previous(self):
        self.select_root()
        f = self.write("a.json", entries())
        for bad in (str(self.tmp / "missing"), str(f), "relative/folder", 12):
            with self.subTest(bad=bad):
                status, _ = self.req("POST", "/api/project", {"project_home": bad})
                self.assertEqual(status, 400)
        self.assertEqual(project_files.get_config()["project_home"], str(self.root.resolve()))

    def test_list_and_eligibility(self):
        self.write("good.json", entries(2))
        self.write("batches/wrapped.json", {"sprites": entries(3)})
        self.write("worlds/one/concepts.json", entries(1))
        self.write("worlds/one/deeper/hidden.json", entries())
        self.write("broken.json", "{ not json")
        self.write("empty.json", [])
        self.write("object.json", {"setting": True})
        self.write("unusable.json", [{"foo": 1}])
        self.write("notes.txt", "a plain description")
        self.write("runs/generated.json", entries())
        self.write("harness_config.json", entries())
        self.select_root()
        fs = self.files()
        self.assertEqual(set(fs), {"good.json", "batches/wrapped.json", "worlds/one/concepts.json",
                                   "broken.json", "empty.json", "object.json", "unusable.json"})
        self.assertTrue(fs["good.json"]["valid"])
        self.assertEqual(fs["good.json"]["entry_count"], 2)
        self.assertEqual(fs["good.json"]["name"], "good.json")
        self.assertTrue(fs["good.json"]["modified"])
        self.assertEqual(fs["batches/wrapped.json"]["entry_count"], 3)
        for name in ("broken.json", "empty.json", "object.json", "unusable.json"):
            with self.subTest(name=name):
                self.assertFalse(fs[name]["valid"])
                self.assertTrue(fs[name]["error"])

        status, _ = self.req("POST", "/api/project", {"include_subfolders": False})
        self.assertEqual(status, 200)
        self.assertEqual(set(self.files()), {"good.json", "broken.json", "empty.json", "object.json", "unusable.json"})

    def test_select_and_start_run(self):
        p = self.write("batches/100% ready.json", entries(2))
        self.select_root()
        status, data = self.req("GET", "/api/project/files?path=" + quote("batches/100% ready.json"))
        self.assertEqual(status, 200, data)
        self.assertTrue(data["file"]["valid"])
        status, data = self.req("POST", "/api/start", {"source": data["file"]["path"], "variants": 1})
        self.assertEqual(status, 200, data)
        self.assertEqual(Path(self.manager.started[0]), p.resolve())

    def test_reject_traversal_and_non_json(self):
        self.write("good.json", entries())
        self.write("notes.txt", "text")
        outside = self.tmp / "outside.json"
        outside.write_text(json.dumps(entries()), encoding="utf-8")
        self.select_root()
        for bad in ("../outside.json", "batches/../../outside.json", "..\\outside.json",
                    str(outside), "/outside.json", "C:/outside.json", "notes.txt", "", "good.json:stream"):
            with self.subTest(bad=bad):
                status, _ = self.req("GET", "/api/project/files?path=" + quote(bad, safe=""))
                self.assertIn(status, (400, 403, 404))
        status, _ = self.req("GET", "/api/project/files?folder=" + quote(str(self.tmp)))
        self.assertEqual(status, 400)

    def test_symlink_outside_project_is_not_read(self):
        outside = self.tmp / "outside.json"
        outside.write_text(json.dumps(entries()), encoding="utf-8")
        try:
            (self.root / "link.json").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available")
        self.select_root()
        f = self.files()["link.json"]
        self.assertFalse(f["valid"])
        status, _ = self.req("GET", "/api/project/files?path=link.json")
        self.assertEqual(status, 403)

    def test_browse_folders(self):
        (self.root / "beta").mkdir()
        (self.root / "Alpha").mkdir()
        self.write("good.json", entries())
        status, data = self.req("GET", "/api/project/browse?path=" + quote(str(self.root)))
        self.assertEqual(status, 200, data)
        self.assertEqual([f["name"] for f in data["folders"]], ["Alpha", "beta"])
        self.assertEqual(data["parent"], str(self.tmp.resolve()))
        self.assertIsNone(project_files.get_config()["project_home"])
        status, _ = self.req("GET", "/api/project/browse?path=" + quote(str(self.tmp / "missing")))
        self.assertEqual(status, 404)

    def test_cross_origin_change_rejected(self):
        status, _ = self.req("POST", "/api/project", {"project_home": str(self.root)},
                             headers={"Origin": "http://example.invalid"})
        self.assertEqual(status, 403)
        self.assertFalse(self.config.exists())

    def test_page_has_no_preset_source(self):
        html = (HARNESS / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('class="small quickpick"', html)
        self.assertIn('<input type="text" id="filepath" value=""', html)
        self.assertIn('id="fileupload"', html)


if __name__ == "__main__":
    unittest.main()
