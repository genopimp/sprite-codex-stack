# -*- coding: utf-8 -*-
"""Tests for the Windows-safe atomic JSON write in runner.write_json_atomic.

Covers recovery from transient PermissionError ([WinError 5] Access is denied)
on os.replace, the direct-write fallback when replace keeps being denied, temp
file cleanup, concurrent writers on the same path, and _persist_state never
raising into the pipeline thread.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import runner  # noqa: E402


def _leftover_tmps(directory: Path):
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".tmp"))


class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_atomic_"))
        self.path = self.tmp / "state.json"
        self.sleep = mock.patch.object(runner.time, "sleep").start()
        self.addCleanup(mock.patch.stopall)

    def test_plain_write_roundtrip_and_no_tmp(self):
        runner.write_json_atomic(self.path, {"stage": "preparing_prompts", "n": 1})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["n"], 1)
        self.assertEqual(_leftover_tmps(self.tmp), [])

    def test_recovers_when_replace_denied_a_few_times(self):
        real_replace = runner.os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] <= 3:
                raise PermissionError(5, "Access is denied", str(src), None, str(dst))
            return real_replace(src, dst)

        with mock.patch.object(runner.os, "replace", side_effect=flaky):
            runner.write_json_atomic(self.path, {"ok": True, "attempt": "retry"})
        self.assertEqual(calls["n"], 4)
        self.assertEqual(self.sleep.call_count, 3)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"ok": True, "attempt": "retry"})
        self.assertEqual(_leftover_tmps(self.tmp), [])

    def test_falls_back_to_direct_write_when_replace_always_denied(self):
        self.path.write_text('{"old": true}', encoding="utf-8")
        denied = PermissionError(5, "Access is denied")
        with mock.patch.object(runner.os, "replace", side_effect=denied) as rep:
            runner.write_json_atomic(self.path, {"fallback": True})
        self.assertEqual(rep.call_count, runner._REPLACE_ATTEMPTS)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"fallback": True})
        self.assertEqual(_leftover_tmps(self.tmp), [])

    def test_direct_write_fallback_is_retried(self):
        real_write = Path.write_text
        fails = {"n": 0}

        def flaky_write(self_, data, *a, **kw):
            if self_ == self.path and fails["n"] < 2:
                fails["n"] += 1
                raise PermissionError(5, "Access is denied")
            return real_write(self_, data, *a, **kw)

        with mock.patch.object(runner.os, "replace", side_effect=PermissionError(5, "denied")), \
                mock.patch.object(Path, "write_text", flaky_write):
            runner.write_json_atomic(self.path, {"direct": 3})
        self.assertEqual(fails["n"], 2)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"direct": 3})
        self.assertEqual(_leftover_tmps(self.tmp), [])

    def test_non_permission_oserror_is_raised_after_retries(self):
        with mock.patch.object(runner.os, "replace", side_effect=OSError(28, "No space left")):
            with self.assertRaises(OSError):
                runner.write_json_atomic(self.path, {"x": 1})
        self.assertEqual(_leftover_tmps(self.tmp), [])

    def test_backoff_is_short_and_capped(self):
        self.assertAlmostEqual(runner._replace_backoff(0), 0.02)
        self.assertLessEqual(runner._replace_backoff(50), 0.15)

    def test_concurrent_writers_same_path(self):
        errors = []
        names = set()
        real_replace = runner.os.replace

        def record(src, dst):
            names.add(Path(src).name)
            return real_replace(src, dst)

        def worker(tid):
            try:
                for i in range(40):
                    runner.write_json_atomic(self.path, {"thread": tid, "i": i})
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        with mock.patch.object(runner.os, "replace", side_effect=record):
            threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
        self.assertEqual(errors, [])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIn("thread", data)
        self.assertEqual(_leftover_tmps(self.tmp), [])
        # unique temp names per thread
        self.assertGreater(len(names), 1)
        for n in names:
            self.assertTrue(n.startswith(".state.json."), n)


class PersistStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_persist_"))
        self.mgr = runner.RunManager(self.tmp / "runs")
        self.mgr.state = {"run_id": "20261226_141950", "stage": "preparing_prompts", "log": []}

    def test_persist_state_swallows_oserror_and_warns(self):
        err = io.StringIO()
        with mock.patch.object(runner, "write_json_atomic",
                               side_effect=PermissionError(5, "Access is denied")), \
                mock.patch.object(sys, "stderr", err):
            self.mgr._persist_state()  # must not raise
            self.mgr.log("still running")  # log() persists too; must not raise
        self.assertIn("could not persist state.json", err.getvalue())

    def test_persist_state_writes_normally(self):
        self.mgr._persist_state()
        p = self.tmp / "runs" / "20261226_141950" / "state.json"
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["stage"], "preparing_prompts")


if __name__ == "__main__":
    unittest.main()
