# -*- coding: utf-8 -*-
"""Tests for the Local (Alienware) / Monolith (Remote) LLM selector.

Covers GET /api/llm-health (healthy + vision, loading, offline, presets,
url validation) and runner.py local vs monolith GPU-swap behaviour.
Everything is mocked or served by a throwaway local HTTP stub: no real
llama-server is contacted, stopped or started, and no SDXL bake runs.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import runner  # noqa: E402
import server  # noqa: E402


class _StubLlama:
    """Tiny llama-server lookalike: /health + /props."""

    def __init__(self, health_code=200, health_body=None, props=None):
        self.health_code = health_code
        self.health_body = health_body if health_body is not None else {"status": "ok"}
        self.props = props if props is not None else {
            "model_alias": "qwen4-35b-a3b",
            "modalities": {"vision": True, "audio": False},
        }
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/health":
                    return self._send(stub.health_code, stub.health_body)
                if self.path == "/props":
                    return self._send(200, stub.props)
                return self._send(404, {"error": "nope"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _closed_port_url():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


class TestResolveLlm(unittest.TestCase):
    def test_default_is_local(self):
        self.assertEqual(runner.resolve_llm(), ("local", "http://127.0.0.1:8080"))
        self.assertEqual(runner.resolve_llm(None, None), ("local", "http://127.0.0.1:8080"))
        self.assertEqual(runner.DEFAULT_LLM_TARGET, "local")

    def test_presets(self):
        self.assertEqual(runner.resolve_llm("monolith"),
                         ("monolith", "http://192.168.53.51:8080"))
        self.assertEqual(runner.resolve_llm("Monolith"),
                         ("monolith", "http://192.168.53.51:8080"))
        self.assertEqual(runner.resolve_llm("local"),
                         ("local", "http://127.0.0.1:8080"))

    def test_url_matching_preset_maps_to_name(self):
        self.assertEqual(runner.resolve_llm(None, "http://192.168.53.51:8080/"),
                         ("monolith", "http://192.168.53.51:8080"))

    def test_unknown_target_rejected(self):
        with self.assertRaises(ValueError):
            runner.resolve_llm("cloud")

    def test_bad_url_rejected(self):
        for bad in ("file:///etc/passwd", "ftp://x", "javascript:alert(1)",
                    "192.168.53.51:8080", "http://"):
            with self.assertRaises(ValueError, msg=bad):
                runner.resolve_llm(None, bad)

    def test_remote_detection(self):
        self.assertFalse(runner.is_remote_llm("local", "http://127.0.0.1:8080"))
        self.assertTrue(runner.is_remote_llm("monolith", "http://192.168.53.51:8080"))
        self.assertTrue(runner.is_remote_llm("custom", "http://192.168.53.51:8080"))


class TestCheckLlmHealth(unittest.TestCase):
    def test_healthy_with_vision(self):
        stub = _StubLlama()
        try:
            info = runner.check_llm_health(None, stub.url)
            self.assertTrue(info["ok"])
            self.assertEqual(info["status"], "ok")
            self.assertTrue(info["vision"])
            self.assertEqual(info["model_alias"], "qwen4-35b-a3b")
            self.assertIn("Up", info["message"])
            self.assertIn("vision", info["message"])
        finally:
            stub.close()

    def test_loading(self):
        stub = _StubLlama(health_code=503, health_body={
            "error": {"code": 503, "message": "Loading model",
                      "type": "unavailable_error"}})
        try:
            info = runner.check_llm_health(None, stub.url)
            self.assertFalse(info["ok"])
            self.assertEqual(info["status"], "loading")
        finally:
            stub.close()

    def test_offline_custom(self):
        info = runner.check_llm_health(None, _closed_port_url(), timeout=1.0)
        self.assertFalse(info["ok"])
        self.assertEqual(info["status"], "offline")
        self.assertIn("Offline", info["message"])
        self.assertIn("needs to be started", info["message"])

    def test_offline_presets_messages(self):
        dead = _closed_port_url()
        with mock.patch.dict(runner.LLM_TARGETS, {"local": dead, "monolith": dead}):
            loc = runner.check_llm_health("local", timeout=1.0)
            mon = runner.check_llm_health("monolith", timeout=1.0)
        self.assertEqual(loc["target"], "local")
        self.assertEqual(loc["status"], "offline")
        self.assertIn("Alienware", loc["message"])
        self.assertEqual(mon["target"], "monolith")
        self.assertIn("Monolith", mon["message"])
        self.assertIn("Offline", mon["message"])


class TestLlmHealthEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_llm_"))
        cls.httpd = server.make_server(host="127.0.0.1", port=0,
                                       runs_dir=cls.tmp / "runs",
                                       manager=mock.Mock(busy=lambda: False),
                                       uploads_dir=cls.tmp / "uploads")
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def get(self, path):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path)
        r = conn.getresponse()
        data = json.loads(r.read().decode("utf-8"))
        conn.close()
        return r.status, data

    def test_endpoint_healthy_via_url(self):
        stub = _StubLlama()
        try:
            from urllib.parse import quote
            status, data = self.get("/api/llm-health?url=" + quote(stub.url, safe=""))
            self.assertEqual(status, 200)
            for key in ("ok", "target", "url", "status", "vision", "model_alias", "message"):
                self.assertIn(key, data)
            self.assertTrue(data["ok"])
            self.assertEqual(data["status"], "ok")
            self.assertTrue(data["vision"])
            self.assertEqual(data["model_alias"], "qwen4-35b-a3b")
        finally:
            stub.close()

    def test_endpoint_target_presets(self):
        stub = _StubLlama()
        try:
            with mock.patch.dict(runner.LLM_TARGETS,
                                 {"local": stub.url, "monolith": stub.url}):
                for target in ("local", "monolith"):
                    status, data = self.get("/api/llm-health?target=" + target)
                    self.assertEqual(status, 200)
                    self.assertEqual(data["target"], target)
                    self.assertEqual(data["url"], stub.url)
                    self.assertTrue(data["ok"])
                # no params -> default local
                status, data = self.get("/api/llm-health")
                self.assertEqual(status, 200)
                self.assertEqual(data["target"], "local")
                self.assertEqual(data["default_target"], "local")
        finally:
            stub.close()

    def test_endpoint_offline(self):
        dead = _closed_port_url()
        with mock.patch.dict(runner.LLM_TARGETS, {"monolith": dead}):
            status, data = self.get("/api/llm-health?target=monolith")
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertEqual(data["status"], "offline")
        self.assertIn("Offline", data["message"])
        self.assertIn("Monolith", data["message"])

    def test_endpoint_rejects_bad_inputs(self):
        for q in ("?target=cloud", "?url=file:///etc/passwd", "?url=ftp://x"):
            status, data = self.get("/api/llm-health" + q)
            self.assertEqual(status, 400, q)
            self.assertIn("error", data)


class _FakeProc:
    returncode = 0
    stdout = iter(())

    def wait(self):
        return 0

    def poll(self):
        return 0


class TestRunnerLlmSwap(unittest.TestCase):
    """Drive RunManager._pipeline with every side effect mocked."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_swap_"))
        self.src = self.tmp / "d.json"
        self.src.write_text(json.dumps([{"name": "T", "description": "a tester"}]),
                            encoding="utf-8")

    def _run(self, **kw):
        mgr = runner.RunManager(self.tmp / "runs")
        calls = {"stop": 0, "start": 0, "wait": 0, "rewrite_urls": [],
                 "qa_urls": [], "up_urls": [], "popen": 0}

        def fake_stop(*a, **k):
            calls["stop"] += 1
            return [4242]  # pretend a local llama-server was running

        def fake_start(*a, **k):
            calls["start"] += 1

        def fake_wait(*a, **k):
            calls["wait"] += 1
            return True

        def fake_up(timeout=3.0, base_url=None):
            calls["up_urls"].append(base_url)
            return True

        def fake_rewrite(text, timeout=90.0, base_url=None):
            calls["rewrite_urls"].append(base_url)
            return None

        def fake_qa(desc, uri, timeout=180.0, base_url=None):
            calls["qa_urls"].append(base_url)
            return '{"accuracy": 7, "render_quality": 7, "anchor_ease": 7, "style_cohesion": 7}'

        def fake_popen(*a, **k):
            calls["popen"] += 1
            return _FakeProc()

        def fake_prepare_img(path):
            # pretend the snapped PNG exists
            return object()

        real_exists = Path.exists

        def exists(p):
            if p.suffix == ".png":
                return "snapped" in p.parts
            return real_exists(p)

        with mock.patch.object(runner, "stop_llama", fake_stop), \
             mock.patch.object(runner, "start_llama", fake_start), \
             mock.patch.object(runner, "wait_llama_health", fake_wait), \
             mock.patch.object(runner, "llama_pids", lambda: []), \
             mock.patch.object(runner.subprocess, "Popen", fake_popen), \
             mock.patch.object(runner.prompts, "llama_is_up", fake_up), \
             mock.patch.object(runner.prompts, "rewrite_prompt", fake_rewrite), \
             mock.patch.object(runner.qa, "ask_qwen_score", fake_qa), \
             mock.patch.object(runner.qa, "prepare_qa_image", fake_prepare_img), \
             mock.patch.object(runner.qa, "image_to_data_uri", lambda img: "data:,"), \
             mock.patch.object(runner, "check_llm_health",
                               lambda t=None, u=None, timeout=3.0: {
                                   "ok": True, "message": "Up"}), \
             mock.patch.object(Path, "exists", exists):
            rid = mgr.start(str(self.src), variants=1, **kw)
            mgr.thread.join(timeout=30)
        state = json.loads((mgr.runs_dir / rid / "state.json").read_text(encoding="utf-8"))
        return mgr, calls, state

    def test_default_local_behaviour_unchanged(self):
        mgr, calls, state = self._run()
        self.assertEqual(state["stage"], "done", state.get("log"))
        self.assertEqual(state["llm_target"], "local")
        self.assertEqual(state["llm_url"], "http://127.0.0.1:8080")
        self.assertEqual(calls["stop"], 1)
        self.assertEqual(calls["start"], 1)   # local llama-server restarted
        self.assertEqual(calls["wait"], 1)
        self.assertEqual(calls["popen"], 1)   # baker launched (mocked)
        self.assertEqual(calls["rewrite_urls"], ["http://127.0.0.1:8080"])
        self.assertEqual(calls["qa_urls"], ["http://127.0.0.1:8080"])

    def test_monolith_stops_local_but_never_restarts_it(self):
        mgr, calls, state = self._run(llm_target="monolith")
        self.assertEqual(state["stage"], "done", state.get("log"))
        self.assertEqual(state["llm_target"], "monolith")
        self.assertEqual(state["llm_url"], "http://192.168.53.51:8080")
        self.assertEqual(calls["stop"], 1)    # local llama still stopped for SDXL
        self.assertEqual(calls["start"], 0)   # never restarted
        self.assertEqual(calls["wait"], 0)
        self.assertEqual(calls["rewrite_urls"], ["http://192.168.53.51:8080"])
        self.assertEqual(calls["up_urls"], ["http://192.168.53.51:8080"])
        self.assertEqual(calls["qa_urls"], ["http://192.168.53.51:8080"])
        self.assertTrue(any("not restarting Alienware" in l for l in state["log"]))

    def _run_failing_render(self, target):
        mgr = runner.RunManager(self.tmp / "runs")
        started = []
        with mock.patch.object(runner, "stop_llama", lambda *a, **k: [4242]), \
             mock.patch.object(runner.RunManager, "_render_stage",
                               side_effect=RuntimeError("boom")), \
             mock.patch.object(runner, "start_llama", lambda: started.append(1)), \
             mock.patch.object(runner, "wait_llama_health", lambda *a, **k: True), \
             mock.patch.object(runner.prompts, "llama_is_up",
                               lambda timeout=3.0, base_url=None: False), \
             mock.patch.object(runner, "llama_pids", lambda: []):
            mgr.start(str(self.src), llm_target=target)
            mgr.thread.join(timeout=10)
        self.assertEqual(mgr.state["stage"], "failed")
        self.assertTrue(mgr.stopped_llama)
        return started

    def test_monolith_exception_does_not_restart_local(self):
        self.assertEqual(self._run_failing_render("monolith"), [])

    def test_local_exception_still_restores_local(self):
        self.assertTrue(self._run_failing_render("local"))  # restored

    def test_start_rejects_unknown_target(self):
        mgr = runner.RunManager(self.tmp / "runs")
        with self.assertRaises(ValueError):
            mgr.start(str(self.src), llm_target="cloud")


if __name__ == "__main__":
    unittest.main()
