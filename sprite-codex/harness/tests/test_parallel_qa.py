# -*- coding: utf-8 -*-
"""Parallel SDXL render + remote (Monolith) QA pipelining.

All side effects are mocked: fake baker processes write tiny PNGs, QA is a
stub, and llama-server is never contacted, stopped or started. No SDXL bake.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import runner  # noqa: E402

ENTRIES = [
    {"id": "alpha_imp", "category": "item", "description": "a small alpha imp"},
    {"id": "beta_imp", "category": "item", "description": "a small beta imp"},
    {"id": "gamma_imp", "category": "item", "description": "a small gamma imp"},
]
MONO = runner.LLM_TARGETS["monolith"]


def write_png(path: Path) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (8, 8), (200, 30, 30, 255)).save(path)


def score_json(v=7):
    return json.dumps({"accuracy": v, "render_quality": v, "anchor_ease": v,
                       "style_cohesion": v})


class FakeBaker:
    """Stands in for bake_art.py. `script(out_dir, emit)` drives output."""

    def __init__(self, script, rc=0):
        self.returncode = None
        self._rc = rc
        self._killed = threading.Event()
        self.stdout = self._gen(script)

    def _gen(self, script):
        yield from script(self)

    def wait(self):
        self.returncode = -9 if self._killed.is_set() else self._rc
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        self._killed.set()


def out_from_cmd(cmd):
    return Path(cmd[cmd.index("--out") + 1])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_parallel_"))
        self.src = self.tmp / "d.json"
        self.src.write_text(json.dumps(ENTRIES), encoding="utf-8")
        self.events = []
        self.qa_calls = []
        self.started_llama = []

    def patches(self, baker_factory, health_ok=True, qa_hook=None):
        events = self.events

        def fake_popen(cmd, *a, **k):
            return baker_factory(out_from_cmd(cmd))

        def fake_qa(desc, uri, timeout=180.0, base_url=None):
            self.qa_calls.append((desc, base_url, threading.current_thread().name))
            events.append(("qa", desc, time.time()))
            if qa_hook:
                qa_hook(desc)
            return score_json(8)

        def fake_start():
            self.started_llama.append(time.time())
            events.append(("start_llama", None, time.time()))

        return [
            mock.patch.object(runner, "stop_llama", lambda *a, **k: []),
            mock.patch.object(runner, "start_llama", fake_start),
            mock.patch.object(runner, "wait_llama_health", lambda *a, **k: True),
            mock.patch.object(runner, "llama_pids", lambda: []),
            mock.patch.object(runner.subprocess, "Popen", fake_popen),
            mock.patch.object(runner.prompts, "llama_is_up",
                              lambda timeout=3.0, base_url=None: False),
            mock.patch.object(runner.qa, "ask_qwen_score", fake_qa),
            mock.patch.object(runner.qa, "prepare_qa_image", lambda p: object()),
            mock.patch.object(runner.qa, "image_to_data_uri", lambda img: "data:,"),
            mock.patch.object(runner, "check_llm_health",
                              lambda t=None, u=None, timeout=3.0: {
                                  "ok": health_ok, "message": "Up" if health_ok else "Offline"}),
        ]

    def run_pipeline(self, baker_factory, target="monolith", health_ok=True,
                     qa_hook=None, during=None, timeout=40):
        mgr = runner.RunManager(self.tmp / "runs")
        ps = self.patches(baker_factory, health_ok, qa_hook)
        for p in ps:
            p.start()
        try:
            rid = mgr.start(str(self.src), variants=1, rewrite=False, llm_target=target)
            if during:
                during(mgr)
            mgr.thread.join(timeout=timeout)
            self.assertFalse(mgr.thread.is_alive(), "pipeline thread hung")
        finally:
            for p in ps:
                p.stop()
        run_dir = mgr.runs_dir / rid
        state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        rp = run_dir / "results.json"
        results = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else []
        return mgr, state, results


def sprite_path(out, iid):
    return out / "snapped" / "item" / f"{iid}_v0.png"


class TestParallelQA(Base):
    def test_qa_runs_while_baker_still_rendering(self):
        scored_first = threading.Event()
        observed = {}

        def qa_hook(desc):
            if "alpha" in desc:
                scored_first.set()

        def script(baker):
            out = baker.out
            write_png(sprite_path(out, "alpha_imp"))
            yield "[1/3] item/alpha_imp_v0 seed=3000 1.0s"
            # Block until the remote QA worker has scored sprite #1. If QA
            # only ran after rendering, this would time out.
            observed["first_scored_before_second_render"] = scored_first.wait(15)
            observed["baker_alive_when_scored"] = True
            write_png(sprite_path(out, "beta_imp"))
            yield "[2/3] item/beta_imp_v0 seed=3001 1.0s"
            write_png(sprite_path(out, "gamma_imp"))
            yield "[3/3] item/gamma_imp_v0 seed=3002 1.0s"
            yield "DONE"

        def factory(out):
            b = FakeBaker(script)
            b.out = out
            return b

        mgr, state, results = self.run_pipeline(factory, qa_hook=qa_hook)
        self.assertTrue(observed.get("first_scored_before_second_render"),
                        "QA of sprite #1 did not happen while the baker was still running")
        self.assertTrue(state["parallel_qa"])
        self.assertEqual(state["stage"], "done")
        self.assertEqual(len(results), 3)
        self.assertEqual(state["qa_done"], 3)
        self.assertEqual(state["scored_count"], 3)
        self.assertTrue(all(r["scores"] for r in results))
        self.assertTrue(all(u == MONO for _, u, _ in self.qa_calls))
        self.assertEqual(len(self.qa_calls), 3, "each sprite scored exactly once")
        self.assertTrue(any(t == "parallel-qa" for _, _, t in self.qa_calls))
        self.assertEqual(self.started_llama, [])
        self.assertTrue(all(p["status"] == "scored" for p in state["sprite_pips"]))

    def test_catchup_scan_scores_png_without_stdout_line(self):
        def script(baker):
            out = baker.out
            write_png(sprite_path(out, "alpha_imp"))
            yield "[1/3] item/alpha_imp_v0 seed=3000 1.0s"
            # beta written but its progress line is never printed (missed)
            write_png(sprite_path(out, "beta_imp"))
            write_png(sprite_path(out, "gamma_imp"))
            yield "[3/3] item/gamma_imp_v0 seed=3002 1.0s"
            yield "DONE"

        def factory(out):
            b = FakeBaker(script)
            b.out = out
            return b

        mgr, state, results = self.run_pipeline(factory)
        self.assertEqual(state["stage"], "done")
        ids = sorted(r["id"] for r in results)
        self.assertEqual(ids, ["alpha_imp", "beta_imp", "gamma_imp"])
        self.assertEqual(len(self.qa_calls), 3)
        self.assertTrue(any("catch-up: queued 1" in ln for ln in state["log"]))

    def test_local_mode_stays_sequential(self):
        qa_during_render = []
        baker_done = threading.Event()

        def qa_hook(desc):
            qa_during_render.append(not baker_done.is_set())

        def script(baker):
            out = baker.out
            for n, e in enumerate(ENTRIES, 1):
                write_png(sprite_path(out, e["id"]))
                yield f"[{n}/3] item/{e['id']}_v0 seed=3000 1.0s"
                time.sleep(0.3)
            yield "DONE"
            baker_done.set()

        def factory(out):
            b = FakeBaker(script)
            b.out = out
            return b

        mgr, state, results = self.run_pipeline(factory, target="local", qa_hook=qa_hook)
        self.assertFalse(state["parallel_qa"])
        self.assertEqual(state["stage"], "done")
        self.assertEqual(len(results), 3)
        self.assertEqual(qa_during_render, [False, False, False])
        self.assertEqual(len(self.started_llama), 1)
        first_qa = min(t for kind, _, t in self.events if kind == "qa")
        self.assertGreater(first_qa, self.started_llama[0])
        self.assertFalse(any(t == "parallel-qa" for _, _, t in self.qa_calls))

    def test_remote_unreachable_falls_back_to_post_render_qa(self):
        def script(baker):
            out = baker.out
            for n, e in enumerate(ENTRIES, 1):
                write_png(sprite_path(out, e["id"]))
                yield f"[{n}/3] item/{e['id']}_v0 seed=3000 1.0s"
            yield "DONE"

        def factory(out):
            b = FakeBaker(script)
            b.out = out
            return b

        mgr, state, results = self.run_pipeline(factory, health_ok=False)
        self.assertFalse(state["parallel_qa"])
        self.assertEqual(state["stage"], "done")
        self.assertEqual(len(results), 3)

    def test_cancel_mid_render_stops_worker(self):
        release = threading.Event()
        rendering = threading.Event()

        def script(baker):
            out = baker.out
            write_png(sprite_path(out, "alpha_imp"))
            yield "[1/3] item/alpha_imp_v0 seed=3000 1.0s"
            rendering.set()
            # simulate a long render until killed
            while not baker._killed.wait(0.05):
                if release.is_set():
                    break
            return

        def factory(out):
            b = FakeBaker(script)
            b.out = out
            return b

        def during(mgr):
            self.assertTrue(rendering.wait(10))
            time.sleep(0.5)
            self.assertTrue(mgr.cancel())

        mgr, state, results = self.run_pipeline(factory, during=during, timeout=20)
        self.assertEqual(state["stage"], "cancelled")
        alive = [t.name for t in threading.enumerate() if t.name == "parallel-qa" and t.is_alive()]
        self.assertEqual(alive, [], "parallel QA worker still running after cancel")
        self.assertEqual(len(results), 1)

    def test_incomplete_png_is_not_complete(self):
        p = self.tmp / "half.png"
        write_png(p)
        data = p.read_bytes()
        self.assertTrue(runner.png_is_complete(p))
        p.write_bytes(data[:-6])
        self.assertFalse(runner.png_is_complete(p))
        self.assertFalse(runner.png_is_complete(self.tmp / "missing.png"))


if __name__ == "__main__":
    unittest.main()
