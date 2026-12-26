# -*- coding: utf-8 -*-
"""Tests for live pipeline progress + sprite telemetry in state.json.

Verifies prep_done/prep_total, current_item, items_per_min, eta_seconds,
avg_score/best_score/scored_count/last_sprite and sprite_pips transitions
across prompt prep -> render -> visual QA -> done.

Every side effect is mocked: no llama-server is contacted, stopped or
started, and no SDXL bake runs.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import runner  # noqa: E402

ENTRIES = [
    {"id": "orchid_crowned_pilgrim", "name": "Orchid Pilgrim", "description": "a pilgrim crowned with orchids"},
    {"id": "moss_knight", "name": "Moss Knight", "description": "a knight covered in moss"},
    {"id": "ember_fox", "name": "Ember Fox", "description": "a fox made of embers"},
]
# overall == the uniform component score (weights sum to 1)
QA_SCORES = [8.0, 6.0, 9.0, 4.0, 7.0, 5.0]


def _score_json(v):
    return json.dumps({"accuracy": v, "render_quality": v, "anchor_ease": v,
                       "style_cohesion": v})


class TestProgressMetrics(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_progress_"))
        self.src = self.tmp / "d.json"
        self.src.write_text(json.dumps(ENTRIES), encoding="utf-8")

    def _drive(self, variants=2, rewrite=True):
        mgr = runner.RunManager(self.tmp / "runs")
        snaps = {"prep": [], "render": [], "qa": [], "stages": []}
        ids = [e["id"] for e in ENTRIES]
        qa_calls = {"n": 0}

        def snap(bucket):
            snaps[bucket].append(copy.deepcopy(mgr.state))

        real_set_stage = mgr.set_stage

        def spy_stage(stage, **extra):
            real_set_stage(stage, **extra)
            snaps["stages"].append((stage, copy.deepcopy(mgr.state)))

        mgr.set_stage = spy_stage

        def fake_rewrite(text, timeout=90.0, base_url=None):
            time.sleep(0.01)
            snap("prep")  # state while this description is being rewritten
            return None

        lines = []
        n = 0
        total = len(ids) * variants
        for iid in ids:
            for k in range(variants):
                n += 1
                lines.append(f"[{n}/{total}] item/{iid}_v{k} seed={3000 + k} 4.2s")
        lines.append("DONE")

        class Proc:
            returncode = 0

            def __init__(self):
                self.stdout = self._gen()

            def _gen(self):
                for ln in lines:
                    yield ln
                    time.sleep(0.005)
                    snap("render")  # state right after the baker line was processed

            def wait(self):
                return 0

            def poll(self):
                return 0

        def fake_qa(desc, uri, timeout=180.0, base_url=None):
            snap("qa")  # state while this sprite is being scored
            v = QA_SCORES[qa_calls["n"] % len(QA_SCORES)]
            qa_calls["n"] += 1
            time.sleep(0.005)
            return _score_json(v)

        real_exists = Path.exists

        def exists(p):
            if p.suffix == ".png":
                return "snapped" in p.parts
            return real_exists(p)

        with mock.patch.object(runner, "stop_llama", lambda *a, **k: []), \
             mock.patch.object(runner, "start_llama", lambda *a, **k: None), \
             mock.patch.object(runner, "wait_llama_health", lambda *a, **k: True), \
             mock.patch.object(runner, "llama_pids", lambda: []), \
             mock.patch.object(runner.subprocess, "Popen", lambda *a, **k: Proc()), \
             mock.patch.object(runner.prompts, "llama_is_up",
                               lambda timeout=3.0, base_url=None: True), \
             mock.patch.object(runner.prompts, "rewrite_prompt", fake_rewrite), \
             mock.patch.object(runner.qa, "ask_qwen_score", fake_qa), \
             mock.patch.object(runner.qa, "prepare_qa_image", lambda p: object()), \
             mock.patch.object(runner.qa, "image_to_data_uri", lambda img: "data:,"), \
             mock.patch.object(runner, "check_llm_health",
                               lambda t=None, u=None, timeout=3.0: {"ok": True, "message": "Up"}), \
             mock.patch.object(Path, "exists", exists):
            rid = mgr.start(str(self.src), variants=variants, rewrite=rewrite,
                            llm_target="monolith")
            mgr.thread.join(timeout=30)
        final = json.loads((mgr.runs_dir / rid / "state.json").read_text(encoding="utf-8"))
        return mgr, snaps, final

    # -- tests ---------------------------------------------------------------
    def test_prep_progress(self):
        mgr, snaps, final = self._drive()
        prep = snaps["prep"]
        self.assertEqual(len(prep), 3)
        for i, s in enumerate(prep):
            self.assertEqual(s["stage"], "preparing_prompts")
            self.assertEqual(s["prep_total"], 3)
            self.assertEqual(s["prep_done"], i)          # not yet finished this one
            self.assertEqual(s["current_item"], ENTRIES[i]["id"])
            active = [p["id"] for p in s["sprite_pips"] if p["status"] == "active"]
            self.assertEqual(active, [f"{ENTRIES[i]['id']}_v0", f"{ENTRIES[i]['id']}_v1"])
        self.assertIsNone(prep[0]["items_per_min"])
        self.assertIsNone(prep[0]["eta_seconds"])
        # after the first rewrite finished, throughput + ETA appear
        done_states = [st for stage, st in snaps["stages"]]
        self.assertEqual(final["prep_done"], 3)
        self.assertEqual(final["prep_total"], 3)
        self.assertEqual(len(final["sprite_pips"]), 6)

    def test_prep_rate_and_eta_after_first_item(self):
        mgr = runner.RunManager(self.tmp / "runs")
        mgr.state = {"run_id": None, "stage": "preparing_prompts",
                     "stage_started_at": time.time() - 30.0, "variants": 1}
        mgr._update_rate(0, 4)
        self.assertIsNone(mgr.state["items_per_min"])
        self.assertIsNone(mgr.state["eta_seconds"])
        mgr._update_rate(1, 4)
        self.assertAlmostEqual(mgr.state["items_per_min"], 2.0, delta=0.1)
        self.assertAlmostEqual(mgr.state["eta_seconds"], 90, delta=2)
        mgr._update_rate(4, 4)
        self.assertIsNone(mgr.state["eta_seconds"])  # nothing remaining

    def test_prep_without_rewrite_still_counts(self):
        mgr, snaps, final = self._drive(rewrite=False)
        self.assertEqual(final["prep_done"], 3)
        self.assertEqual(final["prep_total"], 3)
        self.assertEqual(final["stage"], "done")

    def test_render_progress_and_pips(self):
        mgr, snaps, final = self._drive()
        renders = [s for s in snaps["render"] if s["stage"] == "rendering"]
        # one snapshot per baker line (6 progress lines + DONE)
        prog = [s for s in renders if s["render_done"] > 0]
        self.assertGreaterEqual(len(prog), 6)
        order = [f"{e['id']}_v{k}" for e in ENTRIES for k in range(2)]
        for s in prog[:6]:
            d = s["render_done"]
            by_id = {p["id"]: p for p in s["sprite_pips"]}
            for pid in order[:d]:
                self.assertEqual(by_id[pid]["status"], "rendered", (d, pid))
            if d < 6:
                self.assertEqual(s["current_item"], order[d])
                self.assertEqual(by_id[order[d]]["status"], "active")
                self.assertIsNotNone(s["items_per_min"])
                self.assertIsNotNone(s["eta_seconds"])
                self.assertGreater(s["items_per_min"], 0)
            else:
                self.assertIsNone(s["eta_seconds"])
        self.assertEqual(final["render_done"], 6)

    def test_stage_clock_resets_and_current_cleared(self):
        mgr, snaps, final = self._drive()
        stages = dict()
        for stage, st in snaps["stages"]:
            stages.setdefault(stage, st)
        seq = [stage for stage, _ in snaps["stages"]]
        self.assertEqual(seq[0], "preparing_prompts")
        self.assertIn("rendering", seq)
        self.assertIn("visual_qa", seq)
        self.assertEqual(seq[-1], "done")
        times = [stages[s]["stage_started_at"] for s in
                 ("preparing_prompts", "rendering", "visual_qa", "done")]
        self.assertEqual(times, sorted(times))
        self.assertGreaterEqual(stages["rendering"]["stage_started_at"],
                                stages["preparing_prompts"]["stage_started_at"])
        self.assertIsNone(stages["rendering"]["items_per_min"])  # reset on transition
        self.assertIsNone(final["current_item"])
        self.assertIsNotNone(final["started_at"])
        self.assertIsNotNone(final["finished_at"])
        self.assertGreaterEqual(final["finished_at"], final["started_at"])

    def test_qa_scores_and_pips(self):
        mgr, snaps, final = self._drive()
        qa = snaps["qa"]
        self.assertEqual(len(qa), 6)
        order = [f"{e['id']}_v{k}" for e in ENTRIES for k in range(2)]
        for i, s in enumerate(qa):
            self.assertEqual(s["stage"], "visual_qa")
            self.assertEqual(s["current_item"], order[i])
            self.assertEqual(s["qa_done"], i)
            self.assertEqual(s["scored_count"], i)
            by_id = {p["id"]: p for p in s["sprite_pips"]}
            self.assertEqual(by_id[order[i]]["status"], "active")
            for pid in order[:i]:
                self.assertEqual(by_id[pid]["status"], "scored")
        self.assertIsNone(qa[0]["avg_score"])
        self.assertAlmostEqual(qa[1]["avg_score"], 8.0)
        self.assertAlmostEqual(qa[2]["avg_score"], 7.0)      # (8+6)/2
        self.assertAlmostEqual(qa[2]["best_score"], 8.0)
        self.assertEqual(qa[2]["last_sprite"], {"id": order[1], "score": 6.0})
        self.assertIsNotNone(qa[1]["items_per_min"])
        self.assertIsNotNone(qa[1]["eta_seconds"])

        self.assertEqual(final["stage"], "done")
        self.assertEqual(final["scored_count"], 6)
        self.assertAlmostEqual(final["avg_score"], round(sum(QA_SCORES) / 6, 2))
        self.assertAlmostEqual(final["best_score"], 9.0)
        self.assertEqual(final["last_sprite"], {"id": order[5], "score": 5.0})
        self.assertTrue(all(p["status"] == "scored" for p in final["sprite_pips"]))
        self.assertEqual([p["score"] for p in final["sprite_pips"]], QA_SCORES)
        self.assertIsNone(final["current_item"])

    def test_single_variant_pip_ids(self):
        mgr, snaps, final = self._drive(variants=1)
        self.assertEqual([p["id"] for p in final["sprite_pips"]],
                         [e["id"] for e in ENTRIES])
        self.assertTrue(all(p["status"] == "scored" for p in final["sprite_pips"]))

    def test_backward_compatible_fields(self):
        mgr, snaps, final = self._drive()
        for key in ("run_id", "stage", "source", "variants", "size", "rewrite",
                    "llm_target", "llm_url", "created", "render_done",
                    "render_total", "qa_done", "qa_total", "error", "log"):
            self.assertIn(key, final)
        self.assertEqual(final["llm_target"], "monolith")
        self.assertEqual(final["qa_total"], 6)

    def test_set_stage_idle_clears_current(self):
        mgr = runner.RunManager(self.tmp / "runs")
        mgr.state["current_item"] = "x"
        mgr.set_stage("rendering")
        t0 = mgr.state["stage_started_at"]
        self.assertEqual(mgr.state["current_item"], "x")
        mgr.state["current_item"] = "y"
        mgr.set_stage("idle")
        self.assertIsNone(mgr.state["current_item"])
        self.assertGreaterEqual(mgr.state["stage_started_at"], t0)


if __name__ == "__main__":
    unittest.main()
