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

    def test_backfill_creates_gen1_and_pool_file(self):
        self.seed()
        pool = self.store.get_pool()
        self.assertTrue((self.runs / "pool.json").exists())
        ids = {s["id"] for s in pool["sprites"]}
        self.assertEqual(ids, {"mycelial_cantor", "reliquary_ooze", "mirrorback_doppel"})
        mc = next(s for s in pool["sprites"] if s["id"] == "mycelial_cantor")
        self.assertEqual(len(mc["generations"]), 2)
        self.assertTrue(all(g["gen"] == 1 for g in mc["generations"]))
        self.assertEqual(mc["status"], "unreviewed")
        self.assertEqual(mc["latest"]["variant"], 1)  # best-scoring variant of gen 1
        self.assertEqual(pool["counts"], {"active": 3, "loop": 0, "final": 0,
                                          "dropped": 0, "unreviewed": 3, "total": 3})

    def test_backfill_is_idempotent(self):
        self.seed()
        self.store.get_pool()
        before = json.loads((self.runs / "pool.json").read_text())
        self.store.backfill()
        after = json.loads((self.runs / "pool.json").read_text())
        self.assertEqual(before["sprites"], after["sprites"])
        self.assertEqual(len(after["sprites"]["mycelial_cantor"]["generations"]), 2)

    def test_backfill_picks_up_new_run_later(self):
        self.seed()
        self.store.get_pool()
        write_run(self.runs, "20261226_160000", [result("20261226_160000", "new_sprite", 0, 6.0)])
        pool = self.store.get_pool()
        self.assertIn("new_sprite", {s["id"] for s in pool["sprites"]})

    def test_status_transitions_and_selected_variant(self):
        self.seed()
        self.store.get_pool()
        sp = self.store.set_status("mycelial_cantor", "loop", run_id="20261226_144304",
                                   variant=1, user_note="more faces in the crown")
        self.assertEqual(sp["status"], "loop")
        self.assertEqual(sp["selected_variant"], {"run_id": "20261226_144304", "variant": 1})
        self.assertEqual(sp["user_note"], "more faces in the crown")
        sp = self.store.set_status("reliquary_ooze", "final", run_id="20261226_144304", variant=0)
        self.assertEqual(sp["status"], "final")
        sp = self.store.set_status("mirrorback_doppel", "dropped")
        self.assertEqual(sp["status"], "dropped")
        counts = self.store.get_pool()["counts"]
        self.assertEqual((counts["loop"], counts["final"], counts["dropped"], counts["active"]),
                         (1, 1, 1, 2))
        sp = self.store.set_status("mirrorback_doppel", "unreviewed")
        self.assertEqual(sp["status"], "unreviewed")
        # persisted across store instances
        again = lineage.LineageStore(self.runs).get_sprite("mycelial_cantor")
        self.assertEqual(again["status"], "loop")
        with self.assertRaises(ValueError):
            self.store.set_status("mycelial_cantor", "maybe")
        with self.assertRaises(KeyError):
            self.store.set_status("nope", "loop")

    def test_status_survives_backfill_of_changed_results(self):
        self.seed()
        self.store.get_pool()
        self.store.set_status("reliquary_ooze", "final")
        write_run(self.runs, "20261226_144304", [
            result("20261226_144304", "reliquary_ooze", 0, 4.1),
        ], stage="visual_qa")
        sp = self.store.get_pool()["sprites"]
        ro = next(s for s in sp if s["id"] == "reliquary_ooze")
        self.assertEqual(ro["status"], "final")

    def _add_chain(self):
        self.seed()
        self.store.get_pool()
        self.store.set_status("mycelial_cantor", "loop", run_id="20261226_144304", variant=1)
        self.store.record_result("20261226_150000", result(
            "20261226_150000", "mycelial_cantor", 0, 6.6, prompt="gen2 prompt",
            generation=2, parent_gen=1, parent_run_id="20261226_144304", parent_variant=1))
        self.store.record_result("20261226_150000", result(
            "20261226_150000", "mycelial_cantor", 1, 6.0, prompt="gen2 prompt",
            generation=2, parent_gen=1, parent_run_id="20261226_144304", parent_variant=1))
        self.store.set_status("mycelial_cantor", "loop", run_id="20261226_150000", variant=0)
        self.store.record_result("20261226_153000", result(
            "20261226_153000", "mycelial_cantor", 0, 6.3, prompt="gen3 prompt",
            generation=3, parent_gen=2, parent_run_id="20261226_150000", parent_variant=0))

    def test_lineage_chain_and_score_delta(self):
        self._add_chain()
        lin = self.store.get_lineage("mycelial_cantor")
        chain = lin["chain"]
        self.assertEqual([c["gen"] for c in chain], [1, 2, 3])
        self.assertEqual([(c["run_id"], c["variant"]) for c in chain],
                         [("20261226_144304", 1), ("20261226_150000", 0), ("20261226_153000", 0)])
        self.assertIsNone(chain[0]["score_delta"])
        self.assertAlmostEqual(chain[1]["score_delta"], 1.4)
        self.assertAlmostEqual(chain[2]["score_delta"], -0.3)
        self.assertEqual(lin["latest_gen"], 3)
        sp = self.store.get_sprite("mycelial_cantor")
        self.assertEqual(sp["n_generations"], 3)
        self.assertTrue(sp["ready_to_review"] is False or sp["status"] == "loop")

    def test_loop_candidates_use_selected_variant_and_skip_final_dropped(self):
        self.seed()
        self.store.get_pool()
        self.store.set_status("mycelial_cantor", "loop", run_id="20261226_144304", variant=1,
                              user_note="spore crown")
        self.store.set_status("reliquary_ooze", "final")
        self.store.set_status("mirrorback_doppel", "dropped")
        ents = self.store.loop_candidates()
        self.assertEqual([e["id"] for e in ents], ["mycelial_cantor"])
        e = ents[0]
        self.assertEqual(e["previous_prompt"], "Front-facing mushroom priest")
        self.assertEqual(e["previous_qa"]["overall"], 5.2)
        self.assertEqual(e["parent_variant"], 1)
        self.assertEqual(e["parent_gen"], 1)
        self.assertEqual(e["generation"], 2)
        self.assertEqual(e["user_note"], "spore crown")
        # explicit ids still exclude final/dropped
        self.assertEqual(self.store.loop_candidates(["reliquary_ooze", "mirrorback_doppel"]), [])
        self.assertEqual([x["id"] for x in self.store.loop_candidates(["reliquary_ooze", "mycelial_cantor"])],
                         ["mycelial_cantor"])

    def test_finish_loop_resets_only_loop(self):
        self.seed()
        self.store.get_pool()
        self.store.set_status("mycelial_cantor", "loop")
        self.store.set_status("reliquary_ooze", "final")
        self.store.finish_loop(["mycelial_cantor", "reliquary_ooze"], "r")
        self.assertEqual(self.store.get_sprite("mycelial_cantor")["status"], "unreviewed")
        self.assertEqual(self.store.get_sprite("reliquary_ooze")["status"], "final")

    def test_concurrent_records_do_not_lose_generations(self):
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

    def test_corrupt_pool_is_rebuilt_from_runs(self):
        self.seed()
        (self.runs / "pool.json").write_text("{not json", encoding="utf-8")
        pool = self.store.get_pool()
        self.assertEqual(pool["counts"]["total"], 3)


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
        self.store.set_status("mycelial_cantor", "loop", run_id="20261226_144304", variant=1,
                              user_note="more faces")
        self.store.set_status("lodestone_hermit", "loop")
        self.store.set_status("reliquary_ooze", "final")
        self.store.set_status("mirrorback_doppel", "dropped")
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
        self.assertEqual(sorted(e["id"] for e in entries), ["lodestone_hermit", "mycelial_cantor"])
        manifest = json.loads((self.runs / rid / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(i["id"] for i in manifest["items"]), ["lodestone_hermit", "mycelial_cantor"])
        self.assertNotEqual(manifest["base_seed"], 3000)
        by_id = {c["prev"]: c for c in self.refine_calls}
        self.assertIn("Front-facing mushroom priest", by_id)
        c = by_id["Front-facing mushroom priest"]
        self.assertEqual(c["qa"]["notes"], "crown faces missing")
        self.assertEqual(c["note"], "more faces")
        pool = json.loads((self.runs / "pool.json").read_text(encoding="utf-8"))
        mc = pool["sprites"]["mycelial_cantor"]
        g2 = [g for g in mc["generations"] if g["run_id"] == rid]
        self.assertEqual(len(g2), 2)
        for g in g2:
            self.assertEqual(g["gen"], 2)
            self.assertEqual(g["parent_gen"], 1)
            self.assertEqual(g["parent_run_id"], "20261226_144304")
            self.assertEqual(g["parent_variant"], 1)
            self.assertIn("spore crown faces", g["sdxl_prompt"])
        self.assertEqual(mc["status"], "unreviewed")
        lin = self.store.get_lineage("mycelial_cantor")
        self.assertEqual([x["gen"] for x in lin["chain"]], [1, 2])
        self.assertAlmostEqual(lin["chain"][1]["score_delta"], 1.8)
        self.assertEqual(pool["sprites"]["lodestone_hermit"]["status"], "unreviewed")
        self.assertEqual(pool["sprites"]["reliquary_ooze"]["status"], "final")
        self.assertEqual(pool["sprites"]["mirrorback_doppel"]["status"], "dropped")
        self.assertTrue(self.store.get_sprite("mycelial_cantor")["ready_to_review"])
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
        self.store.set_status("mycelial_cantor", "unreviewed")
        self.store.set_status("lodestone_hermit", "unreviewed")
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
        sp = self.store.get_sprite("alpha_imp")
        self.assertIsNotNone(sp)
        self.assertEqual(sp["generations"][0]["gen"], 1)
        self.assertEqual(sp["generations"][0]["run_id"], rid)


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
        code, data = self.req("POST", "/api/curation", {"id": "mycelial_cantor", "status": "loop",
                                                         "run_id": "20261226_144304", "variant": 1})
        self.assertEqual(code, 200)
        self.assertEqual(data["sprite"]["status"], "loop")
        self.assertEqual(data["counts"]["loop"], 1)
        code, data = self.req("POST", "/api/curation", {"id": "mycelial_cantor", "user_note": "brighter"})
        self.assertEqual(code, 200)
        self.assertEqual(data["sprite"]["user_note"], "brighter")
        self.assertEqual(data["sprite"]["status"], "loop")
        code, data = self.req("GET", "/api/lineage/mycelial_cantor")
        self.assertEqual(code, 200)
        self.assertEqual(len(data["chain"]), 1)
        self.assertEqual(data["chain"][0]["gen"], 1)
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
        self.req("POST", "/api/curation", {"id": "reliquary_ooze", "status": "loop"})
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
