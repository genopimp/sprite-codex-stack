# -*- coding: utf-8 -*-
"""Refinement loop, pool curation (Loop / Final / Drop) and sprite lineage.

All side effects are mocked: fake baker processes write tiny PNGs, QA and
prompt refinement are stubs, llama-server is never contacted, stopped or
started. No SDXL bake.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import lineage  # noqa: E402
import prompts  # noqa: E402
import runner  # noqa: E402
import server  # noqa: E402

MONO = runner.LLM_TARGETS["monolith"]


def scores(overall, notes="ok", **kw):
    d = {"accuracy": overall, "render_quality": overall, "anchor_ease": overall,
         "style_cohesion": overall, "overall": overall, "notes": notes,
         "pass_flag": overall >= 6}
    d.update(kw)
    return d


def result(run_id, sid, variant=0, overall=5.0, prompt=None, notes="ok", cat="class", **extra):
    rec = {
        "run_id": run_id, "id": sid, "name": sid.replace("_", " ").title(),
        "category": cat, "variant": variant,
        "description": f"description of {sid}",
        "sdxl_prompt": prompt or f"prompt for {sid}",
        "image": f"media/{run_id}/snapped/{cat}/{sid}_v{variant}.png",
        "banded_image": f"media/{run_id}/banded/{cat}/{sid}_v{variant}.png",
        "scores": scores(overall, notes) if overall is not None else None,
        "error": None if overall is not None else "QA failed: no JSON object in QA response",
    }
    rec.update(extra)
    return rec


def write_run(runs, run_id, results, stage="done", entries=None, mode=None):
    d = runs / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "results.json").write_text(json.dumps(results), encoding="utf-8")
    st = {"run_id": run_id, "stage": stage, "created": "2026-12-26T14:43:04"}
    if mode:
        st["mode"] = mode
    (d / "state.json").write_text(json.dumps(st), encoding="utf-8")
    if entries is not None:
        (d / "entries.json").write_text(json.dumps(entries), encoding="utf-8")
    return d


class TmpBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_refine_"))
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        self.store = lineage.LineageStore(self.runs)


# ------------------------------------------------------------ lineage store
class TestLineageStore(TmpBase):
    def seed(self):
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "mycelial_cantor", 0, None),
            result("20261226_144304", "mycelial_cantor", 1, 5.2, prompt="Front-facing mushroom priest"),
            result("20261226_144304", "reliquary_ooze", 0, 3.7),
            result("20261226_144304", "mirrorback_doppel", 1, 7.4),
        ])

    @staticmethod
    def iid(run, sid, v):
        return f"{run}:{sid}_v{v}"

    def by_iid(self, pool=None):
        pool = pool or self.store.get_pool()
        return {x["instance_id"]: x for x in pool["instances"]}

    def test_backfill_creates_one_instance_per_rendered_variant(self):
        self.seed()
        pool = self.store.get_pool()
        self.assertTrue((self.runs / "pool.json").exists())
        self.assertEqual(pool["schema_version"], 2)
        ids = {x["instance_id"] for x in pool["instances"]}
        self.assertEqual(ids, {
            "20261226_144304:mycelial_cantor_v0", "20261226_144304:mycelial_cantor_v1",
            "20261226_144304:reliquary_ooze_v0", "20261226_144304:mirrorback_doppel_v1"})
        for x in pool["instances"]:
            self.assertEqual(x["generation"], 1)
            self.assertIsNone(x["parent_instance_id"])
            self.assertEqual(x["status"], "unreviewed")
            self.assertRegex(x["short_id"], r"^SP-[0-9A-F]{6,}$")
        self.assertEqual(pool["family_counts"]["mycelial_cantor"], 2)
        self.assertEqual(pool["counts"], {"active": 4, "loop": 0, "final": 0,
                                          "dropped": 0, "unreviewed": 4, "total": 4})

    def test_backfill_is_idempotent(self):
        self.seed()
        self.store.get_pool()
        before = json.loads((self.runs / "pool.json").read_text())
        self.store.backfill()
        after = json.loads((self.runs / "pool.json").read_text())
        self.assertEqual(before["instances"], after["instances"])
        self.assertEqual(len(after["instances"]), 4)

    def test_backfill_picks_up_new_run_later(self):
        self.seed()
        self.store.get_pool()
        write_run(self.runs, "20261226_160000", [result("20261226_160000", "new_sprite", 0, 6.0)])
        pool = self.store.get_pool()
        self.assertIn("new_sprite", {s["base_id"] for s in pool["instances"]})

    def test_sibling_instances_keep_independent_status_and_notes(self):
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "mycelial_cantor", 0, 4.0),
            result("20261226_144304", "mycelial_cantor", 1, 5.2),
            result("20261226_144304", "mycelial_cantor", 2, 6.1),
        ])
        self.store.get_pool()
        v0 = self.iid("20261226_144304", "mycelial_cantor", 0)
        v1 = self.iid("20261226_144304", "mycelial_cantor", 1)
        v2 = self.iid("20261226_144304", "mycelial_cantor", 2)
        self.store.set_status(v0, "loop", user_note="more faces in the crown")
        self.store.set_status(v1, "final", user_note="keep this one")
        sp = self.store.set_status(v2, "dropped")
        self.assertEqual(sp["status"], "dropped")
        m = self.by_iid()
        self.assertEqual((m[v0]["status"], m[v0]["user_note"]), ("loop", "more faces in the crown"))
        self.assertEqual((m[v1]["status"], m[v1]["user_note"]), ("final", "keep this one"))
        self.assertEqual((m[v2]["status"], m[v2]["user_note"]), ("dropped", ""))
        counts = self.store.get_pool()["counts"]
        self.assertEqual((counts["loop"], counts["final"], counts["dropped"], counts["active"]),
                         (1, 1, 1, 2))
        self.assertEqual(len(self.store.get_pool(filter="dropped")["instances"]), 1)
        self.assertEqual(len(self.store.get_pool(filter="active")["instances"]), 2)
        self.assertEqual(len(self.store.get_pool(filter="loop")["instances"]), 1)
        # short_id addresses the same instance
        self.store.set_status(m[v2]["short_id"].lower(), "unreviewed")
        self.assertEqual(self.store.get_instance(v2)["status"], "unreviewed")
        # persisted across store instances
        again = lineage.LineageStore(self.runs).get_instance(v0)
        self.assertEqual(again["status"], "loop")
        with self.assertRaises(ValueError):
            self.store.set_status(v0, "maybe")
        with self.assertRaises(KeyError):
            self.store.set_status("nope:none_v0", "loop")

    def test_status_survives_backfill_of_changed_results(self):
        self.seed()
        self.store.get_pool()
        ro = self.iid("20261226_144304", "reliquary_ooze", 0)
        self.store.set_status(ro, "final")
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "reliquary_ooze", 0, 4.1),
        ], stage="visual_qa")
        self.assertEqual(self.store.get_pool() and self.by_iid()[ro]["status"], "final")

    def _add_chain(self):
        self.seed()
        self.store.get_pool()
        p1 = self.iid("20261226_144304", "mycelial_cantor", 1)
        self.store.set_status(p1, "loop")
        for v, sc in ((0, 6.6), (1, 6.0)):
            self.store.record_result("20261226_150000", result(
                "20261226_150000", "mycelial_cantor_g2_0", v, sc, prompt="gen2 prompt",
                base_id="mycelial_cantor", generation=2, parent_gen=1,
                parent_run_id="20261226_144304", parent_variant=1, parent_instance_id=p1))
        p2 = self.iid("20261226_150000", "mycelial_cantor_g2_0", 0)
        self.store.set_status(p2, "loop")
        self.store.record_result("20261226_153000", result(
            "20261226_153000", "mycelial_cantor_g3_0", 0, 6.3, prompt="gen3 prompt",
            base_id="mycelial_cantor", generation=3, parent_gen=2,
            parent_run_id="20261226_150000", parent_variant=0, parent_instance_id=p2))

    def test_family_lineage_returns_all_instances_with_parents_and_deltas(self):
        self._add_chain()
        lin = self.store.get_lineage("mycelial_cantor")
        self.assertEqual(lin["base_id"], "mycelial_cantor")
        self.assertEqual(lin["family_size"], 5)
        self.assertEqual([(g["generation"], len(g["instances"])) for g in lin["generations"]],
                         [(1, 2), (2, 2), (3, 1)])
        m = {x["instance_id"]: x for x in lin["instances"]}
        g2 = m["20261226_150000:mycelial_cantor_g2_0_v0"]
        g2b = m["20261226_150000:mycelial_cantor_g2_0_v1"]
        g3 = m["20261226_153000:mycelial_cantor_g3_0_v0"]
        self.assertEqual(g2["parent_instance_id"], "20261226_144304:mycelial_cantor_v1")
        self.assertEqual(g2b["parent_instance_id"], "20261226_144304:mycelial_cantor_v1")
        self.assertEqual(g3["parent_instance_id"], "20261226_150000:mycelial_cantor_g2_0_v0")
        self.assertEqual(g3["parent_short_id"], g2["short_id"])
        self.assertIsNone(m["20261226_144304:mycelial_cantor_v1"]["score_delta"])
        self.assertAlmostEqual(g2["score_delta"], 1.4)
        self.assertAlmostEqual(g2b["score_delta"], 0.8)
        self.assertAlmostEqual(g3["score_delta"], -0.3)
        self.assertEqual(lin["latest_gen"], 3)
        # lineage can also be opened from an instance id or short id
        self.assertEqual(self.store.get_lineage(g3["instance_id"])["family_size"], 5)
        self.assertEqual(self.store.get_lineage(g3["short_id"])["focus_instance_id"], g3["instance_id"])
        self.assertIsNone(self.store.get_lineage("unknown_family"))

    def test_loop_candidates_only_looped_instances_and_skip_final_dropped(self):
        self.seed()
        self.store.get_pool()
        v1 = self.iid("20261226_144304", "mycelial_cantor", 1)
        self.store.set_status(v1, "loop", user_note="spore crown")
        self.store.set_status(self.iid("20261226_144304", "reliquary_ooze", 0), "final")
        self.store.set_status(self.iid("20261226_144304", "mirrorback_doppel", 1), "dropped")
        ents = self.store.loop_candidates()
        self.assertEqual([e["parent_instance_id"] for e in ents], [v1])
        e = ents[0]
        self.assertEqual(e["base_id"], "mycelial_cantor")
        self.assertEqual(e["id"], "mycelial_cantor_g2_0")
        self.assertEqual(e["previous_prompt"], "Front-facing mushroom priest")
        self.assertEqual(e["previous_qa"]["overall"], 5.2)
        self.assertEqual(e["parent_variant"], 1)
        self.assertEqual(e["parent_gen"], 1)
        self.assertEqual(e["generation"], 2)
        self.assertEqual(e["user_note"], "spore crown")
        self.assertTrue(e["parent_short_id"].startswith("SP-"))
        # explicit ids still exclude final/dropped
        self.assertEqual(self.store.loop_candidates([
            self.iid("20261226_144304", "reliquary_ooze", 0),
            self.iid("20261226_144304", "mirrorback_doppel", 1)]), [])
        self.assertEqual([x["parent_instance_id"] for x in self.store.loop_candidates(
            [self.iid("20261226_144304", "reliquary_ooze", 0), v1])], [v1])

    def test_loop_candidates_two_siblings_get_unique_entry_ids(self):
        self.seed()
        self.store.get_pool()
        a = self.iid("20261226_144304", "mycelial_cantor", 0)
        b = self.iid("20261226_144304", "mycelial_cantor", 1)
        self.store.set_status(a, "loop")
        self.store.set_status(b, "loop")
        ents = self.store.loop_candidates()
        self.assertEqual(len(ents), 2)
        self.assertEqual(len({e["id"] for e in ents}), 2)
        self.assertEqual({e["parent_instance_id"] for e in ents}, {a, b})

    def test_finish_loop_resets_only_loop(self):
        self.seed()
        self.store.get_pool()
        mc = self.iid("20261226_144304", "mycelial_cantor", 1)
        ro = self.iid("20261226_144304", "reliquary_ooze", 0)
        self.store.set_status(mc, "loop")
        self.store.set_status(ro, "final")
        self.store.finish_loop([mc, ro], "r")
        self.assertEqual(self.store.get_instance(mc)["status"], "unreviewed")
        self.assertEqual(self.store.get_instance(ro)["status"], "final")

    def test_concurrent_records_do_not_lose_instances(self):
        errs = []

        def worker(i):
            try:
                for k in range(5):
                    self.store.record_result(f"run_{i}", result(f"run_{i}", f"s{i}_{k}", 0, 5.0))
            except Exception as exc:  # noqa: BLE001
                errs.append(exc)
        ths = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        self.assertEqual(errs, [])
        pool = self.store.get_pool()
        self.assertEqual(pool["counts"]["total"], 20)
        self.assertEqual(len({x["short_id"] for x in pool["instances"]}), 20)

    def test_corrupt_pool_is_rebuilt_from_runs(self):
        self.seed()
        (self.runs / "pool.json").write_text("{not json", encoding="utf-8")
        pool = self.store.get_pool()
        self.assertEqual(pool["counts"]["total"], 4)

    def test_every_instance_gets_unique_short_id(self):
        self.seed()
        pool = self.store.get_pool()
        shorts = [x["short_id"] for x in pool["instances"]]
        self.assertTrue(all(shorts))
        self.assertEqual(len(set(shorts)), len(shorts))
        for x in pool["instances"]:
            self.assertEqual(x["short_id"], lineage.short_id_for(x["instance_id"]))
        # persisted
        raw = json.loads((self.runs / "pool.json").read_text())
        self.assertTrue(all(v.get("short_id") for v in raw["instances"].values()))

    def test_legacy_v1_pool_migrates_to_instances(self):
        self.seed()
        legacy = {
            "version": 1,
            "sprites": {
                "mycelial_cantor": {
                    "id": "mycelial_cantor", "name": "Mycelial Cantor", "category": "class",
                    "description": "d", "status": "loop", "user_note": "smoky halo",
                    "selected_variant": {"run_id": "20261226_144304", "variant": 1},
                    "generations": [
                        {"gen": 1, "run_id": "20261226_144304", "variant": 0, "scores": None},
                        {"gen": 1, "run_id": "20261226_144304", "variant": 1,
                         "sdxl_prompt": "Front-facing mushroom priest",
                         "scores": {"overall": 5.2}},
                    ],
                },
                "reliquary_ooze": {
                    "id": "reliquary_ooze", "name": "Reliquary Ooze", "category": "class",
                    "description": "d", "status": "final", "user_note": "",
                    "selected_variant": None,
                    "generations": [{"gen": 1, "run_id": "20261226_144304", "variant": 0,
                                     "scores": {"overall": 3.7}}],
                },
            },
            "ingested_runs": {},
        }
        (self.runs / "pool.json").write_text(json.dumps(legacy), encoding="utf-8")
        pool = self.store.get_pool()
        self.assertEqual(pool["schema_version"], 2)
        m = self.by_iid(pool)
        self.assertEqual(len(m), 4)  # includes mirrorback from disk backfill
        v1 = m["20261226_144304:mycelial_cantor_v1"]
        v0 = m["20261226_144304:mycelial_cantor_v0"]
        self.assertEqual((v1["status"], v1["user_note"]), ("loop", "smoky halo"))
        self.assertEqual((v0["status"], v0["user_note"]), ("unreviewed", ""))
        self.assertEqual(m["20261226_144304:reliquary_ooze_v0"]["status"], "final")
        raw = json.loads((self.runs / "pool.json").read_text())
        self.assertEqual(raw["schema_version"], 2)
        self.assertNotIn("sprites", raw)
        # second load is stable
        again = lineage.LineageStore(self.runs).get_pool()
        self.assertEqual(again["counts"], pool["counts"])


# ------------------------------------------------------------ refine_prompt
class TestRefinePrompt(unittest.TestCase):
    QA = {"accuracy": 4, "render_quality": 6, "anchor_ease": 8, "style_cohesion": 7,
          "overall": 5.9, "notes": "missing spore crown faces; silhouette muddy"}

    def test_payload(self):
        captured = {}

        def fake_post(url, payload, timeout=120.0):
            captured["url"] = url
            captured["payload"] = payload
            return {"choices": [{"message": {"content": '"Hunched fungal priest, spore crown of faces, crisp silhouette"'}}]}
        with mock.patch.object(prompts, "http_json_post", fake_post):
            out = prompts.refine_prompt("A hunched fungal priest", "Front-facing mushroom priest",
                                        self.QA, user_note="add drifting spores",
                                        base_url=MONO)
        self.assertEqual(captured["url"], MONO + "/v1/chat/completions")
        p = captured["payload"]
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(p["temperature"], 0.45)
        self.assertEqual(p["max_tokens"], 512)
        self.assertEqual(p["messages"][0]["content"], prompts.REFINE_SYSTEM)
        user = p["messages"][1]["content"]
        for needle in ("Front-facing mushroom priest", "missing spore crown faces",
                       "add drifting spores", "A hunched fungal priest", "accuracy: 4"):
            self.assertIn(needle, user)
        self.assertIn("accuracy is below 7", prompts.REFINE_SYSTEM)
        self.assertIn("render_quality is below 7", prompts.REFINE_SYSTEM)
        self.assertIn("anchor_ease is below 7", prompts.REFINE_SYSTEM)
        self.assertTrue(out.startswith("Hunched fungal priest"))
        self.assertNotIn('"', out)

    def test_fallback_on_error(self):
        def boom(*a, **k):
            raise OSError("offline")
        with mock.patch.object(prompts, "http_json_post", boom):
            out = prompts.refine_prompt("desc", "previous prompt", self.QA)
        self.assertEqual(out, "previous prompt")

    def test_fallback_on_empty(self):
        with mock.patch.object(prompts, "http_json_post",
                               lambda *a, **k: {"choices": [{"message": {"content": "  "}}]}):
            out = prompts.refine_prompt("desc", "previous prompt", None)
        self.assertEqual(out, "previous prompt")


# ------------------------------------------------------------ mocked pipeline
def write_png(path: Path) -> None:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (8, 8), (40, 180, 90, 255)).save(path)


class FakeBaker:
    def __init__(self, rc=0):
        self.returncode = None
        self._rc = rc
        self.manifest = None
        self.stdout = self._gen()

    def _gen(self):
        man = json.loads(Path(self.manifest).read_text(encoding="utf-8"))
        out = Path(self.out)
        n = 0
        total = len(man["items"]) * int(man.get("variants", 1))
        self.seeds = []
        for it in man["items"]:
            for k in range(int(man.get("variants", 1))):
                n += 1
                write_png(out / "snapped" / it["category"] / f"{it['id']}_v{k}.png")
                write_png(out / "banded" / it["category"] / f"{it['id']}_v{k}.png")
                yield f"[{n}/{total}] {it['category']}/{it['id']}_v{k} seed={man.get('base_seed')}\n"

    def wait(self):
        self.returncode = self._rc
        return self._rc

    def poll(self):
        return self.returncode

    def kill(self):
        pass


class TestRefinementRun(TmpBase):
    def setUp(self):
        super().setUp()
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "mycelial_cantor", 0, 4.0, prompt="mushroom priest v0"),
            result("20261226_144304", "mycelial_cantor", 1, 5.2, prompt="Front-facing mushroom priest",
                   notes="crown faces missing"),
            result("20261226_144304", "reliquary_ooze", 0, 7.0),
            result("20261226_144304", "mirrorback_doppel", 1, 3.0),
            result("20261226_144304", "lodestone_hermit", 0, 4.7),
        ])
        self.store.get_pool()
        self.store.set_status("20261226_144304:mycelial_cantor_v1", "loop",
                              user_note="more faces")
        self.store.set_status("20261226_144304:lodestone_hermit_v0", "loop")
        self.store.set_status("20261226_144304:reliquary_ooze_v0", "final")
        self.store.set_status("20261226_144304:mirrorback_doppel_v1", "dropped")
        self.refine_calls = []
        self.qa_urls = []
        self.bakers = []
        self.started_llama = []

    def patches(self, target_health=True):
        calls = self.refine_calls

        def fake_popen(cmd, *a, **k):
            b = FakeBaker()
            b.manifest = cmd[cmd.index("--manifest") + 1]
            b.out = cmd[cmd.index("--out") + 1]
            self.bakers.append(b)
            return b

        def fake_refine(desc, prev, qa_scores, user_note="", base_url=None, timeout=90.0):
            calls.append({"desc": desc, "prev": prev, "qa": qa_scores,
                          "note": user_note, "base_url": base_url})
            return f"refined {prev} with spore crown faces"

        def fake_qa(desc, uri, timeout=180.0, base_url=None):
            self.qa_urls.append(base_url)
            return json.dumps({"accuracy": 7, "render_quality": 7, "anchor_ease": 7,
                               "style_cohesion": 7, "notes": "better"})

        def fake_start():
            self.started_llama.append(1)

        return [
            mock.patch.object(runner, "stop_llama", lambda *a, **k: []),
            mock.patch.object(runner, "start_llama", fake_start),
            mock.patch.object(runner, "wait_llama_health", lambda *a, **k: True),
            mock.patch.object(runner, "llama_pids", lambda: []),
            mock.patch.object(runner.subprocess, "Popen", fake_popen),
            mock.patch.object(runner.prompts, "llama_is_up", lambda timeout=3.0, base_url=None: True),
            mock.patch.object(runner.prompts, "refine_prompt", fake_refine),
            mock.patch.object(runner.qa, "ask_qwen_score", fake_qa),
            mock.patch.object(runner.qa, "prepare_qa_image", lambda p: object()),
            mock.patch.object(runner.qa, "image_to_data_uri", lambda img: "data:,"),
            mock.patch.object(runner, "check_llm_health",
                              lambda t=None, u=None, timeout=3.0: {"ok": target_health, "message": "Up"}),
        ]

    def run_refine(self, target="local", **kw):
        mgr = runner.RunManager(self.runs)
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            rid = mgr.start_refinement(llm_target=target, variants=2, **kw)
            mgr.thread.join(timeout=40)
            self.assertFalse(mgr.thread.is_alive(), "refinement hung")
        finally:
            for p in ps:
                p.stop()
        state = json.loads((self.runs / rid / "state.json").read_text(encoding="utf-8"))
        return mgr, rid, state

    def _check_common(self, rid, state):
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertEqual(state["mode"], "refine")
        self.assertEqual(state["loop_count"], 2)
        entries = json.loads((self.runs / rid / "entries.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(e["base_id"] for e in entries), ["lodestone_hermit", "mycelial_cantor"])
        self.assertEqual(len({e["id"] for e in entries}), 2)
        manifest = json.loads((self.runs / rid / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(i["id"] for i in manifest["items"]), sorted(e["id"] for e in entries))
        self.assertNotEqual(manifest["base_seed"], 3000)
        by_id = {c["prev"]: c for c in self.refine_calls}
        self.assertIn("Front-facing mushroom priest", by_id)
        c = by_id["Front-facing mushroom priest"]
        self.assertEqual(c["qa"]["notes"], "crown faces missing")
        self.assertEqual(c["note"], "more faces")
        pool = json.loads((self.runs / "pool.json").read_text(encoding="utf-8"))
        insts = pool["instances"]
        g2 = [g for g in insts.values() if g["run_id"] == rid and g["base_id"] == "mycelial_cantor"]
        self.assertEqual(len(g2), 2)
        for g in g2:
            self.assertEqual(g["generation"], 2)
            self.assertEqual(g["parent_instance_id"], "20261226_144304:mycelial_cantor_v1")
            self.assertIn("spore crown faces", g["prompt"])
            self.assertEqual(g["status"], "unreviewed")
            self.assertTrue(g["short_id"].startswith("SP-"))
        self.assertEqual(insts["20261226_144304:mycelial_cantor_v1"]["status"], "unreviewed")
        self.assertEqual(insts["20261226_144304:mycelial_cantor_v0"]["status"], "unreviewed")
        lin = self.store.get_lineage("mycelial_cantor")
        child = next(x for x in lin["instances"] if x["run_id"] == rid and x["variant"] == 0)
        self.assertEqual(child["generation"], 2)
        self.assertAlmostEqual(child["score_delta"], 1.8)
        self.assertEqual(insts["20261226_144304:lodestone_hermit_v0"]["status"], "unreviewed")
        self.assertEqual(insts["20261226_144304:reliquary_ooze_v0"]["status"], "final")
        self.assertEqual(insts["20261226_144304:mirrorback_doppel_v1"]["status"], "dropped")
        log = "\n".join(state.get("log", []))
        self.assertIn("(Gen 2): refined from QA feedback", log)

    def test_local_sequential_refinement(self):
        mgr, rid, state = self.run_refine("local")
        self._check_common(rid, state)
        self.assertFalse(state.get("parallel_qa"))
        self.assertTrue(all(c["base_url"] == runner.LLM_TARGETS["local"] for c in self.refine_calls))

    def test_monolith_parallel_refinement(self):
        mgr, rid, state = self.run_refine("monolith")
        self._check_common(rid, state)
        self.assertTrue(state.get("parallel_qa"))
        self.assertTrue(all(c["base_url"] == MONO for c in self.refine_calls))
        self.assertTrue(all(u == MONO for u in self.qa_urls))
        self.assertEqual(self.started_llama, [])

    def test_no_loop_sprites_raises(self):
        self.store.set_status("20261226_144304:mycelial_cantor_v1", "unreviewed")
        self.store.set_status("20261226_144304:lodestone_hermit_v0", "unreviewed")
        mgr = runner.RunManager(self.runs)
        with self.assertRaises(ValueError):
            mgr.start_refinement()

    def test_normal_batch_run_ingests_gen1(self):
        src = self.tmp / "d.json"
        src.write_text(json.dumps([{"id": "alpha_imp", "category": "item",
                                    "description": "a small alpha imp"}]), encoding="utf-8")
        mgr = runner.RunManager(self.runs)
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            rid = mgr.start(str(src), variants=1, rewrite=False)
            mgr.thread.join(timeout=40)
        finally:
            for p in ps:
                p.stop()
        sp = self.store.get_instance(f"{rid}:alpha_imp_v0")
        self.assertIsNotNone(sp)
        self.assertEqual(sp["generation"], 1)
        self.assertEqual(sp["run_id"], rid)
        self.assertTrue(sp["short_id"].startswith("SP-"))


# ------------------------------------------------------------ server API
class TestRefinementApi(TmpBase):
    @classmethod
    def setUpClass(cls):
        pass

    def setUp(self):
        super().setUp()
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "mycelial_cantor", 1, 5.2),
            result("20261226_144304", "reliquary_ooze", 0, 7.0),
        ])
        self.manager = runner.RunManager(self.runs)
        self.httpd = server.make_server(host="127.0.0.1", port=0, runs_dir=self.runs,
                                        manager=self.manager, uploads_dir=self.tmp / "up")
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_pool_backfills(self):
        code, data = self.req("GET", "/api/pool")
        self.assertEqual(code, 200)
        self.assertEqual(data["counts"]["total"], 2)
        self.assertEqual(data["counts"]["active"], 2)

    def test_curation_and_lineage(self):
        self.req("GET", "/api/pool")
        code, data = self.req("POST", "/api/curation", {"instance_id": "20261226_144304:mycelial_cantor_v1",
                                                         "status": "loop"})
        self.assertEqual(code, 200)
        self.assertEqual(data["instance"]["status"], "loop")
        self.assertEqual(data["counts"]["loop"], 1)
        code, data = self.req("POST", "/api/curation", {"instance_id": "20261226_144304:mycelial_cantor_v1",
                                                         "user_note": "brighter"})
        self.assertEqual(code, 200)
        self.assertEqual(data["instance"]["user_note"], "brighter")
        self.assertEqual(data["instance"]["status"], "loop")
        code, pool = self.req("GET", "/api/pool?filter=loop")
        self.assertEqual([x["instance_id"] for x in pool["instances"]], ["20261226_144304:mycelial_cantor_v1"])
        code, data = self.req("GET", "/api/lineage/mycelial_cantor")
        self.assertEqual(code, 200)
        self.assertEqual(data["family_size"], 1)
        self.assertEqual(data["generations"][0]["generation"], 1)
        code, _ = self.req("GET", "/api/lineage/unknown_one")
        self.assertEqual(code, 404)
        code, _ = self.req("POST", "/api/curation", {"id": "mycelial_cantor", "status": "bogus"})
        self.assertEqual(code, 400)
        code, _ = self.req("POST", "/api/curation", {"id": "ghost", "status": "loop"})
        self.assertEqual(code, 404)
        code, _ = self.req("POST", "/api/curation", {"status": "loop"})
        self.assertEqual(code, 400)

    def test_refine_400_when_nothing_in_loop(self):
        code, data = self.req("POST", "/api/refine", {"llm_target": "monolith"})
        self.assertEqual(code, 400)
        self.assertIn("loop", data["error"])

    def test_refine_starts_and_reports(self):
        self.req("POST", "/api/curation", {"instance_id": "20261226_144304:reliquary_ooze_v0", "status": "loop"})
        started = {}

        def fake_start(sprite_ids=None, variants=2, size=(64, 64), llm_target="local", llm_url=None, generator=None):
            started.update(sprite_ids=sprite_ids, variants=variants, size=size,
                           llm_target=llm_target)
            self.manager.state = {"loop_count": 1}
            return "20261226_160000"
        with mock.patch.object(self.manager, "start_refinement", fake_start):
            code, data = self.req("POST", "/api/refine", {"variants": 3, "size": "64x64",
                                                          "llm_target": "monolith"})
        self.assertEqual(code, 200)
        self.assertEqual(data["run_id"], "20261226_160000")
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["llm_target"], "monolith")
        self.assertEqual(data["llm_url"], MONO)
        self.assertEqual(started["variants"], 3)
        code, _ = self.req("POST", "/api/refine", {"llm_target": "nope"})
        self.assertEqual(code, 400)

    def test_refine_409_when_busy(self):
        with mock.patch.object(self.manager, "busy", lambda: True):
            code, _ = self.req("POST", "/api/refine", {})
        self.assertEqual(code, 409)


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------ per-instance refinement scope
class TestPerInstanceRefinement(TestRefinementRun):
    test_local_sequential_refinement = None
    test_monolith_parallel_refinement = None
    test_no_loop_sprites_raises = None
    test_normal_batch_run_ingests_gen1 = None
    def setUp(self):
        TmpBase.setUp(self)
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "mycelial_cantor", 0, 4.0, prompt="mushroom priest v0",
                   notes="too plain"),
            result("20261226_144304", "mycelial_cantor", 1, 5.2, prompt="Front-facing mushroom priest",
                   notes="crown faces missing"),
            result("20261226_144304", "mycelial_cantor", 2, 6.0, prompt="mushroom priest v2"),
            result("20261226_144304", "reliquary_ooze", 0, 7.0),
        ])
        self.store.get_pool()
        self.refine_calls = []
        self.qa_urls = []
        self.bakers = []
        self.started_llama = []

    def _results(self, rid):
        return json.loads((self.runs / rid / "results.json").read_text(encoding="utf-8"))

    def test_refine_one_looped_instance_leaves_siblings_alone(self):
        self.store.set_status("20261226_144304:mycelial_cantor_v1", "loop", user_note="more faces")
        self.store.set_status("20261226_144304:mycelial_cantor_v2", "final")
        mgr, rid, state = self.run_refine("monolith")
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertEqual(state["loop_count"], 1)
        self.assertEqual(state["loop_ids"], ["20261226_144304:mycelial_cantor_v1"])
        self.assertEqual(len(self.refine_calls), 1)
        self.assertEqual(self.refine_calls[0]["prev"], "Front-facing mushroom priest")
        self.assertEqual(self.refine_calls[0]["note"], "more faces")
        res = self._results(rid)
        self.assertEqual(len(res), 2)
        for r in res:
            self.assertEqual(r["base_id"], "mycelial_cantor")
            self.assertEqual(r["parent_instance_id"], "20261226_144304:mycelial_cantor_v1")
            self.assertEqual(r["instance_id"], f"{rid}:{r['id']}_v{r['variant']}")
            self.assertTrue(r["short_id"].startswith("SP-"))
            self.assertEqual(r["generation"], 2)
        pool = {x["instance_id"]: x for x in self.store.get_pool()["instances"]}
        self.assertEqual(pool["20261226_144304:mycelial_cantor_v1"]["status"], "unreviewed")
        self.assertEqual(pool["20261226_144304:mycelial_cantor_v0"]["status"], "unreviewed")
        self.assertEqual(pool["20261226_144304:mycelial_cantor_v2"]["status"], "final")
        self.assertEqual(self.store.get_pool()["counts"]["loop"], 0)
        log = "\n".join(state.get("log", []))
        parent_short = pool["20261226_144304:mycelial_cantor_v1"]["short_id"]
        self.assertIn(parent_short, log)

    def test_refine_two_looped_siblings_no_collision_exact_parents(self):
        self.store.set_status("20261226_144304:mycelial_cantor_v0", "loop", user_note="note zero")
        self.store.set_status("20261226_144304:mycelial_cantor_v1", "loop", user_note="note one")
        mgr, rid, state = self.run_refine("monolith")
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertEqual(state["loop_count"], 2)
        notes = sorted(c["note"] for c in self.refine_calls)
        self.assertEqual(notes, ["note one", "note zero"])
        entries = json.loads((self.runs / rid / "entries.json").read_text(encoding="utf-8"))
        self.assertEqual(len({e["id"] for e in entries}), 2)
        self.assertEqual({e["base_id"] for e in entries}, {"mycelial_cantor"})
        res = self._results(rid)
        self.assertEqual(len(res), 4)
        self.assertEqual(len({r["sprite_id"] for r in res}), 4)
        self.assertEqual(len({r["instance_id"] for r in res}), 4)
        self.assertEqual(len({r["short_id"] for r in res}), 4)
        out = self.runs / rid / "output" / "snapped" / "class"
        files = sorted(p.name for p in out.glob("*.png"))
        self.assertEqual(len(files), 4)
        by_parent = {}
        for r in res:
            by_parent.setdefault(r["parent_instance_id"], []).append(r)
            self.assertTrue((out / f"{r['sprite_id']}.png").exists())
        self.assertEqual(set(by_parent), {"20261226_144304:mycelial_cantor_v0",
                                          "20261226_144304:mycelial_cantor_v1"})
        pool = {x["instance_id"]: x for x in self.store.get_pool()["instances"]}
        for parent, kids in by_parent.items():
            self.assertEqual(len(kids), 2)
            for k in kids:
                inst = pool[k["instance_id"]]
                self.assertEqual(inst["parent_instance_id"], parent)
                self.assertEqual(inst["parent_short_id"], pool[parent]["short_id"])
                self.assertEqual(inst["base_id"], "mycelial_cantor")
                self.assertEqual(inst["generation"], 2)
        lin = self.store.get_lineage("mycelial_cantor")
        self.assertEqual(lin["family_size"], 7)
        self.assertEqual([(g["generation"], len(g["instances"])) for g in lin["generations"]],
                         [(1, 3), (2, 4)])

    def test_refine_explicit_instance_ids_and_short_ids(self):
        pool = {x["instance_id"]: x for x in self.store.get_pool()["instances"]}
        short = pool["20261226_144304:mycelial_cantor_v2"]["short_id"]
        mgr, rid, state = self.run_refine("monolith", instance_ids=[short])
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertEqual(state["loop_ids"], ["20261226_144304:mycelial_cantor_v2"])
        res = self._results(rid)
        self.assertTrue(res)
        self.assertTrue(all(r["parent_instance_id"] == "20261226_144304:mycelial_cantor_v2" for r in res))

    def test_fresh_run_results_carry_unique_short_ids(self):
        src = self.tmp / "d.json"
        src.write_text(json.dumps([
            {"id": "alpha_imp", "category": "item", "description": "a small alpha imp"},
            {"id": "beta_imp", "category": "item", "description": "a small beta imp"},
        ]), encoding="utf-8")
        mgr = runner.RunManager(self.runs)
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            rid = mgr.start(str(src), variants=2, rewrite=False)
            mgr.thread.join(timeout=40)
        finally:
            for p in ps:
                p.stop()
        res = self._results(rid)
        self.assertEqual(len(res), 4)
        for r in res:
            self.assertEqual(r["instance_id"], f"{rid}:{r['id']}_v{r['variant']}")
            self.assertEqual(r["short_id"], lineage.short_id_for(r["instance_id"]))
            self.assertEqual(r["base_id"], r["id"])
        self.assertEqual(len({r["short_id"] for r in res}), 4)
