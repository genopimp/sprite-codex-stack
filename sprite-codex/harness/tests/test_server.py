# -*- coding: utf-8 -*-
"""Endpoint tests for harness/server.py.

Uses a temporary runs directory, an ephemeral port, and a FakeManager so
NO subprocess / GPU swap / llama-server call is ever made.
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
REPO = HARNESS.parent
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import server  # noqa: E402

# 1x1 transparent PNG
TINY_PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf"
            b"\xc0\xf0\x1f\x00\x09\xd3\x02\xfd\xe5\xd4\x00\x00\x00\x00IEND\xaeB`\x82")


class FakeManager:
    """Drop-in for runner.RunManager that records calls instead of running."""

    def __init__(self, runs_dir: Path):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self._busy = False
        self._n = 0
        self.started = []
        self.cancel_calls = 0
        self.state = {"run_id": None, "stage": "idle"}

    def busy(self):
        return self._busy

    def start(self, source, variants=2, size=(64, 64), rewrite=True,
              llm_target="local", llm_url=None, generator=None, entry_ids=None,
              notify=False):
        if self._busy:
            raise RuntimeError("a run is already in progress")
        self._n += 1
        rid = f"20990101_00000{self._n}"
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
        self.cancel_calls += 1
        if not self._busy:
            return False
        self._busy = False
        return True


class ServerTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_test_"))
        cls.runs = cls.tmp / "runs"
        cls.uploads = cls.tmp / "uploads"
        cls.static = cls.tmp / "static"
        cls.static.mkdir(parents=True, exist_ok=True)
        (cls.static / "index.html").write_text(
            "<html><body>harness test page</body></html>", encoding="utf-8")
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

    # -- helpers ---------------------------------------------------------
    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        ctype = resp.getheader("Content-Type") or ""
        conn.close()
        return status, ctype, data

    def get_json(self, path):
        status, ctype, data = self.request("GET", path)
        return status, json.loads(data.decode("utf-8")) if data else None

    def post_json(self, path, obj):
        status, ctype, data = self.request(
            "POST", path, body=json.dumps(obj).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        return status, json.loads(data.decode("utf-8")) if data else None


class TestBasicEndpoints(ServerTestBase):
    def test_health(self):
        status, data = self.get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ok")

    def test_runs_empty_then_seeded(self):
        status, data = self.get_json("/api/runs")
        self.assertEqual(status, 200)
        self.assertIsInstance(data["runs"], list)
        # seed a past run on disk
        rid = "20981231_235959"
        d = self.runs / rid
        d.mkdir(parents=True, exist_ok=True)
        (d / "state.json").write_text(json.dumps(
            {"run_id": rid, "stage": "done", "created": "2098-12-31T23:59:59",
             "log": ["line1", "line2"]}), encoding="utf-8")
        (d / "results.json").write_text(json.dumps(
            [{"id": "x", "scores": {"overall": 7.5}}]), encoding="utf-8")
        status, data = self.get_json("/api/runs")
        self.assertEqual(status, 200)
        ids = [r["run_id"] for r in data["runs"]]
        self.assertIn(rid, ids)
        # run detail
        status, detail = self.get_json(f"/api/runs/{rid}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["state"]["stage"], "done")
        self.assertEqual(detail["log_tail"], ["line1", "line2"])
        self.assertEqual(len(detail["results"]), 1)

    def test_unknown_run_404(self):
        status, data = self.get_json("/api/runs/does_not_exist")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_bad_run_id_400(self):
        status, _ = self.get_json("/api/runs/..%2f..%2fetc")
        self.assertIn(status, (400, 404))


class TestStartCancel(ServerTestBase):
    def setUp(self):
        self.src = self.tmp / "sources"
        self.src.mkdir(exist_ok=True)
        self.file = self.src / "descs.json"
        self.file.write_text(json.dumps(
            [{"name": "Test Sprite", "description": "a tiny tester"}]),
            encoding="utf-8")

    def test_start_and_409_and_cancel(self):
        # idle -> start
        self.assertFalse(self.manager.busy())
        status, data = self.post_json("/api/start", {
            "source": str(self.file), "variants": 3, "size": "64x64"})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        rid = data["run_id"]
        self.assertTrue(self.manager.busy())
        self.assertEqual(self.manager.started[-1]["variants"], 3)
        self.assertEqual(self.manager.started[-1]["size"], (64, 64))
        # the run is visible immediately
        status, detail = self.get_json(f"/api/runs/{rid}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["state"]["stage"], "preparing_prompts")
        # second start -> 409
        status, data = self.post_json("/api/start", {"source": str(self.file)})
        self.assertEqual(status, 409)
        # cancel
        status, data = self.post_json("/api/cancel", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["cancelled"])
        self.assertFalse(self.manager.busy())
        # cancel again -> not cancelled
        status, data = self.post_json("/api/cancel", {})
        self.assertEqual(status, 200)
        self.assertFalse(data["cancelled"])

    def test_start_missing_source_400(self):
        status, data = self.post_json("/api/start", {"source": str(self.tmp / "nope.json")})
        self.assertEqual(status, 400)

    def test_start_variants_clamped(self):
        status, data = self.post_json("/api/start", {
            "source": str(self.file), "variants": 99, "size": [32, 48]})
        self.assertEqual(status, 200, data)
        self.assertEqual(self.manager.started[-1]["variants"], 4)  # clamped to 1-4
        self.assertEqual(self.manager.started[-1]["size"], (32, 48))
        self.post_json("/api/cancel", {})


class TestUploadAndSources(ServerTestBase):
    def test_multipart_upload(self):
        boundary = "----testboundary123"
        body = (f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="file"; filename="my sprites.json"\r\n'
                "Content-Type: application/json\r\n\r\n"
                '[{"name": "Uploaded One"}]\r\n'
                f"--{boundary}--\r\n").encode("utf-8")
        status, ctype, data = self.request(
            "POST", "/api/upload", body=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        self.assertEqual(status, 200, data)
        info = json.loads(data)
        self.assertTrue(info["ok"])
        saved = self.uploads / info["filename"]
        self.assertTrue(saved.exists())
        self.assertIn("Uploaded One", saved.read_text(encoding="utf-8"))
        # and it can be started by uploaded filename
        status, start = self.post_json("/api/start", {"source": info["filename"]})
        self.assertEqual(status, 200, start)
        self.post_json("/api/cancel", {})

    def test_raw_body_upload(self):
        status, ctype, data = self.request(
            "POST", "/api/upload", body=b"- plain sprite one\n- plain sprite two\n",
            headers={"X-Filename": "raw_list.md"})
        self.assertEqual(status, 200, data)
        info = json.loads(data)
        self.assertEqual(info["filename"], "raw_list.md")
        self.assertTrue((self.uploads / "raw_list.md").exists())

    def test_sources_quick_picks(self):
        status, data = self.get_json("/api/sources")
        self.assertEqual(status, 200)
        names = {s["name"]: s for s in data["sources"]}
        quick = [n for n, s in names.items() if s.get("quick_pick")]
        for expected in ("archetypes.json", "tiers_test.json"):
            if (REPO / expected).exists():
                self.assertIn(expected, quick)


class TestStaticAndMedia(ServerTestBase):
    def test_index_page(self):
        status, ctype, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"harness test page", data)

    def test_media_serving(self):
        rid = "20990202_000000"
        img_rel = "snapped/item/test_v0.png"
        img = self.runs / rid / "output" / img_rel
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(TINY_PNG)
        status, ctype, data = self.request("GET", f"/media/{rid}/{img_rel}")
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "image/png")
        self.assertEqual(data, TINY_PNG)

    def test_traversal_rejected(self):
        # a juicy target OUTSIDE the runs dir
        secret = self.tmp / "secret.png"
        secret.write_bytes(TINY_PNG)
        rid = "20990202_000000"
        for bad in (f"/media/{rid}/../../../secret.png",
                    f"/media/{rid}/..%2f..%2f..%2fsecret.png",
                    "/media/" + rid + "/%2e%2e/%2e%2e/secret.png",
                    f"/media/{rid}/..\\..\\secret.png",
                    "/media/..%2f..%2fsecret.png"):
            status, ctype, data = self.request("GET", bad)
            self.assertNotEqual(status, 200, f"leaked via {bad}")
            self.assertIn(status, (400, 404), f"unexpected {status} for {bad}")

    def test_non_png_media_rejected(self):
        rid = "20990202_000000"
        (self.runs / rid / "output").mkdir(parents=True, exist_ok=True)
        (self.runs / rid / "output" / "notes.txt").write_text("hi", encoding="utf-8")
        status, _, _ = self.request("GET", f"/media/{rid}/notes.txt")
        self.assertEqual(status, 404)

    def test_unknown_media_404(self):
        status, _, _ = self.request("GET", "/media/20990202_000000/snapped/item/nope_v0.png")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()