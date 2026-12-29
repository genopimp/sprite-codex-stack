# -*- coding: utf-8 -*-
"""SH5 tests: optional "notify me when done" completion notice.

- notify.py: signature is an independently computed HMAC-SHA256 over
  "<unix seconds>.<exact compact JSON body>"; one signed call per terminal
  stage; missing config files are a silent no-op.
- runner.py: RunManager sends at most one notice per run when state has
  notify set (done / failed / cancelled / interrupted-on-startup), never
  when notify is off, and a send failure never fails the run (log stays
  free of URL, topic and secret).
- server.py: /api/start accepts notify (bool), default off, stored in
  run state.

All values are dummies; config paths point at temp files only.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import notify  # noqa: E402
import runner  # noqa: E402
import server  # noqa: E402

DUMMY_SECRET = "sh5-dummy-secret"
DUMMY_URL = "http://127.0.0.1:9/never-a-real-endpoint"
DUMMY_TOPIC = "sh5-dummy-topic"


def write_configs(tmp: Path, *, webhook=True, topic=True,
                  secret=DUMMY_SECRET, header="x-llama-core-signature"):
    topic_path = tmp / "ntfy_topic.txt"
    webhook_path = tmp / "webhook.json"
    if topic:
        topic_path.write_text(DUMMY_TOPIC + "\n", encoding="utf-8")
    if webhook:
        cfg = {"url": DUMMY_URL}
        if secret:
            cfg["secret"] = secret
        if header:
            cfg["signature_header"] = header
        webhook_path.write_text(json.dumps(cfg), encoding="utf-8")
    return topic_path, webhook_path


class FakeSender:
    def __init__(self, ok=True, raises=False):
        self.calls = []
        self.ok = ok
        self.raises = raises

    def __call__(self, url, body, headers):
        if self.raises:
            raise OSError("connection refused")
        self.calls.append((url, body, dict(headers)))
        return self.ok


class TestSignature(unittest.TestCase):
    def test_matches_independent_hmac(self):
        body = json.dumps({"event": "sprite_harness_run_end", "stage": "done"},
                          separators=(",", ":"))
        ts = 1712345678
        expected = hmac.new(DUMMY_SECRET.encode("utf-8"),
                            ("%d.%s" % (ts, body)).encode("utf-8"),
                            hashlib.sha256).hexdigest()
        got = notify.sign_payload(DUMMY_SECRET, ts, body)
        self.assertEqual(got, expected)
        self.assertEqual(got, expected.lower())
        self.assertEqual(len(got), 64)
        int(got, 16)  # valid lowercase hex

    def test_signed_request_header_format(self):
        cfg = {"url": DUMMY_URL, "secret": DUMMY_SECRET,
               "signature_header": "x-llama-core-signature"}
        body, headers = notify.build_signed_request(cfg, {"a": 1}, ts=42)
        self.assertEqual(json.loads(body.decode("utf-8")), {"a": 1})
        # compact JSON: re-dumping with compact separators is byte-identical
        self.assertEqual(json.dumps(json.loads(body), separators=(",", ":")),
                         body.decode("utf-8"))
        sig_header = headers["x-llama-core-signature"]
        self.assertTrue(sig_header.startswith("t=42,v1="))
        sig = sig_header.split("v1=", 1)[1]
        expected = hmac.new(DUMMY_SECRET.encode("utf-8"),
                            ("42." + body.decode("utf-8")).encode("utf-8"),
                            hashlib.sha256).hexdigest()
        self.assertEqual(sig, expected)


class TestSendRunEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh5_test_"))
        self.topic_path, self.webhook_path = write_configs(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def send(self, stage, sender=None, log_lines=None):
        state = {"run_id": "20990505_000001", "stage": stage,
                 "source": "sprites.json", "notify": True}
        return notify.send_run_end(
            state, stage=stage, topic_path=self.topic_path,
            webhook_path=self.webhook_path, sender=sender or FakeSender(),
            log=(log_lines.append if log_lines is not None else None))

    def test_each_terminal_stage_one_signed_call(self):
        for stage in ("done", "failed", "cancelled"):
            sender = FakeSender()
            ok = self.send(stage, sender=sender)
            self.assertTrue(ok, stage)
            self.assertEqual(len(sender.calls), 1, stage)
            url, body, headers = sender.calls[0]
            self.assertEqual(url, DUMMY_URL)
            payload = json.loads(body.decode("utf-8"))
            self.assertEqual(payload["stage"], stage)
            self.assertEqual(payload["run_id"], "20990505_000001")
            self.assertEqual(payload["topic"], DUMMY_TOPIC)
            m = headers.get("x-llama-core-signature", "")
            self.assertTrue(m.startswith("t="), m)
            ts, sig = m[2:].split(",v1=")
            expected = hmac.new(DUMMY_SECRET.encode("utf-8"),
                                (ts + "." + body.decode("utf-8")).encode("utf-8"),
                                hashlib.sha256).hexdigest()
            self.assertEqual(sig, expected, stage)

    def test_non_terminal_stage_no_call(self):
        sender = FakeSender()
        ok = self.send("rendering", sender=sender)
        self.assertFalse(ok)
        self.assertEqual(sender.calls, [])

    def test_missing_config_files_are_noop(self):
        missing_topic, missing_webhook = self.tmp / "no.txt", self.tmp / "no.json"
        state = {"run_id": "r", "stage": "done", "notify": True}
        # webhook file missing -> silent no-op (no send at all)
        ok = notify.send_run_end(state, topic_path=missing_topic,
                                 webhook_path=missing_webhook,
                                 sender=FakeSender())
        self.assertFalse(ok)
        # topic file missing but webhook present -> still sends, topic None
        sender = FakeSender()
        ok2 = notify.send_run_end(state, topic_path=missing_topic,
                                  webhook_path=self.webhook_path,
                                  sender=sender)
        self.assertTrue(ok2)
        self.assertEqual(len(sender.calls), 1)
        self.assertIsNone(json.loads(sender.calls[0][1].decode("utf-8"))["topic"])

    def test_default_signature_header_when_unset(self):
        cfg_path = self.tmp / "wh2.json"
        cfg_path.write_text(json.dumps({"url": DUMMY_URL, "secret": DUMMY_SECRET}),
                            encoding="utf-8")
        sender = FakeSender()
        state = {"run_id": "r", "stage": "done", "notify": True}
        ok = notify.send_run_end(state, topic_path=self.topic_path,
                                 webhook_path=cfg_path, sender=sender)
        self.assertTrue(ok)
        self.assertIn(notify.DEFAULT_SIGNATURE_HEADER, sender.calls[0][2])
        self.assertEqual(notify.DEFAULT_SIGNATURE_HEADER, "x-llama-core-signature")

    def test_send_failure_never_raises_and_log_is_generic(self):
        sender = FakeSender(raises=True)
        logs = []
        ok = self.send("done", sender=sender, log_lines=logs)
        self.assertFalse(ok)
        self.assertTrue(logs)
        joined = "\n".join(logs)
        self.assertNotIn(DUMMY_SECRET, joined)
        self.assertNotIn(DUMMY_URL, joined)
        self.assertNotIn(DUMMY_TOPIC, joined)
        self.assertNotIn(DUMMY_TOPIC, joined)


class TestRunManagerNotify(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh5_run_"))
        self.runs = self.tmp / "runs"
        self.topic_path, self.webhook_path = write_configs(self.tmp)
        self.patches = [
            mock.patch.object(notify, "TOPIC_PATH", self.topic_path),
            mock.patch.object(notify, "WEBHOOK_PATH", self.webhook_path),
            mock.patch.object(notify, "_http_post", FakeSender()),
        ]
        for p in self.patches:
            p.start()
        self.sender = notify._http_post

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_manager(self):
        mgr = runner.RunManager(self.runs)
        mgr.state = {"run_id": "20990606_000001", "stage": "preparing_prompts",
                     "source": "sprites.json", "notify": True}
        mgr._notify_sent = False
        return mgr

    def test_done_notifies_once(self):
        mgr = self.make_manager()
        mgr.set_stage("done")
        mgr._maybe_notify("done")  # second attempt must not resend
        self.assertEqual(len(self.sender.calls), 1)
        payload = json.loads(self.sender.calls[0][1].decode("utf-8"))
        self.assertEqual(payload["stage"], "done")

    def test_failed_and_cancelled_notify(self):
        mgr = self.make_manager()
        mgr._maybe_notify("failed")
        self.assertEqual(len(self.sender.calls), 1)
        # fresh run flags: cancelled path
        mgr._notify_sent = False
        mgr.state["stage"] = "rendering"
        mgr._finish_cancelled()
        self.assertEqual(len(self.sender.calls), 2)
        payload = json.loads(self.sender.calls[1][1].decode("utf-8"))
        self.assertEqual(payload["stage"], "cancelled")

    def test_notify_off_sends_nothing(self):
        mgr = self.make_manager()
        mgr.state["notify"] = False
        mgr.set_stage("done")
        mgr._maybe_notify("failed")
        mgr._finish_cancelled()
        self.assertEqual(self.sender.calls, [])

    def test_send_failure_does_not_fail_the_run(self):
        with mock.patch.object(notify, "_http_post", FakeSender(raises=True)):
            mgr = self.make_manager()
            mgr.set_stage("done")  # must not raise
        self.assertEqual(mgr.state["stage"], "done")
        joined = "\n".join(mgr._log)
        self.assertNotIn(DUMMY_SECRET, joined)
        self.assertNotIn(DUMMY_URL, joined)
        self.assertNotIn(DUMMY_TOPIC, joined)

    def test_interrupted_run_notifies_on_startup(self):
        run_dir = self.runs / "20980101_000001"
        run_dir.mkdir(parents=True)
        (run_dir / "state.json").write_text(json.dumps({
            "run_id": "20980101_000001", "stage": "rendering",
            "source": "sprites.json", "notify": True, "log": []}),
            encoding="utf-8")
        runner.RunManager(self.runs)  # recovery happens in __init__
        self.assertEqual(len(self.sender.calls), 1)
        payload = json.loads(self.sender.calls[0][1].decode("utf-8"))
        self.assertEqual(payload["stage"], "failed")
        self.assertEqual(payload["run_id"], "20980101_000001")


class FakeManager:
    """Records start() calls instead of running anything."""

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
        rid = f"20990707_00000{self._n}"
        (self.runs_dir / rid).mkdir(parents=True, exist_ok=True)
        self.state = {"run_id": rid, "stage": "preparing_prompts",
                      "source": source, "variants": variants, "size": list(size),
                      "notify": bool(notify)}
        (self.runs_dir / rid / "state.json").write_text(
            json.dumps(self.state), encoding="utf-8")
        self.started.append({"source": source, "notify": bool(notify)})
        self._busy = True
        return rid

    def cancel(self):
        self._busy = False
        return True


class TestServerNotify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh5_srv_"))
        cls.runs = cls.tmp / "runs"
        cls.static = cls.tmp / "static"
        cls.static.mkdir(parents=True, exist_ok=True)
        (cls.static / "index.html").write_text("<html>sh5</html>", encoding="utf-8")
        cls.manager = FakeManager(cls.runs)
        cls.httpd = server.make_server(
            host="127.0.0.1", port=0, runs_dir=cls.runs, manager=cls.manager,
            static_dir=cls.static, uploads_dir=cls.tmp / "uploads")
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
        self.manager.cancel()

    def post_json(self, path, obj):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", path, body=json.dumps(obj).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, json.loads(data.decode("utf-8")) if data else None

    def start_call(self, extra):
        p = self.src / "s.json"
        p.write_text(json.dumps([{"name": "A", "description": "a sprite"}]),
                     encoding="utf-8")
        status, data = self.post_json("/api/start", dict({"source": str(p)}, **extra))
        self.assertEqual(status, 200, data)
        self.manager.cancel()
        return data

    def test_notify_true_passed_and_reported(self):
        data = self.start_call({"notify": True})
        self.assertTrue(data["notify"])
        self.assertTrue(self.manager.started[-1]["notify"])

    def test_notify_omitted_defaults_off(self):
        data = self.start_call({})
        self.assertFalse(data["notify"])
        self.assertFalse(self.manager.started[-1]["notify"])

    def test_notify_false(self):
        data = self.start_call({"notify": False})
        self.assertFalse(data["notify"])
        self.assertFalse(self.manager.started[-1]["notify"])

    def test_run_state_carries_notify(self):
        data = self.start_call({"notify": True})
        state = json.loads((self.runs / data["run_id"] / "state.json")
                           .read_text(encoding="utf-8"))
        self.assertTrue(state["notify"])


if __name__ == "__main__":
    unittest.main()