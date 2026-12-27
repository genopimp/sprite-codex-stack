# -*- coding: utf-8 -*-
"""Concepts view backend + generator-aware (SDXL vs FLUX.2 klein) prompts,
including Loop -> Concept refinement from QA critique. All LLM HTTP mocked."""
from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

HARNESS = Path(__file__).resolve().parents[1]
REPO = HARNESS.parent
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import clip_trim  # noqa: E402
import concepts  # noqa: E402
import manifest_builder  # noqa: E402
import prompts  # noqa: E402
import runner  # noqa: E402
import server  # noqa: E402

FLUX = "comfyui_flux2_klein"
LONG_FLUX = ("A hunched fungal priest with a pale bone-white knitted mycelium body and a "
             "club-shaped umber cap head split by a vertical slit mouth, ") * 12


def chat_reply(content):
    return {"choices": [{"message": {"content": content}}]}


class PromptGeneratorAwareTests(unittest.TestCase):
    def _capture(self, reply):
        calls = []

        def fake_post(url, payload, timeout=120.0):
            calls.append((url, payload))
            return chat_reply(reply)
        return calls, fake_post

    def test_sdxl_rewrite_uses_sdxl_system_by_default(self):
        calls, fake = self._capture("pale mushroom priest, slit cap head")
        with mock.patch.object(prompts, "http_json_post", fake):
            out = prompts.rewrite_prompt("mushroom priest")
        self.assertEqual(out, "pale mushroom priest, slit cap head")
        self.assertEqual(calls[0][1]["messages"][0]["content"], prompts.REWRITE_SYSTEM)
        self.assertEqual(calls[0][1]["max_tokens"], 512)

    def test_flux_rewrite_uses_flux_system_and_keeps_rich_text(self):
        rich = "A hunched fungal priest, pale bone-white mycelium body, dusty lavender spore cloud. " * 6
        calls, fake = self._capture('"' + rich + '"')
        with mock.patch.object(prompts, "http_json_post", fake):
            out = prompts.rewrite_prompt("mushroom priest", generator=FLUX)
        p = calls[0][1]
        self.assertEqual(p["messages"][0]["content"], prompts.REWRITE_SYSTEM_FLUX)
        self.assertEqual(p["max_tokens"], 768)
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        self.assertGreater(len(out.split()), 60)
        self.assertFalse(out.startswith('"'))

    def test_flux_system_prompt_requirements(self):
        for sysmsg in (prompts.REWRITE_SYSTEM_FLUX, prompts.REFINE_SYSTEM_FLUX):
            self.assertIn("90-150 words", sysmsg)
            self.assertIn("cfg=1", sysmsg)
            self.assertIn("primary, secondary and accent colors", sysmsg)
            self.assertIn("no ground", sysmsg)

    def test_structured_spec_is_passed_to_qwen(self):
        calls, fake = self._capture("x")
        spec = {"colors": {"primary": "deep oxblood crimson", "accent": "glowing cyan"},
                "materials": "tarnished brass", "props_motifs": "brass lantern"}
        with mock.patch.object(prompts, "http_json_post", fake):
            prompts.rewrite_prompt("lantern monk", generator=FLUX, structured_spec=spec)
            prompts.rewrite_prompt("lantern monk", structured_spec=spec)
        for _, p in calls:
            user = p["messages"][1]["content"]
            self.assertIn("deep oxblood crimson", user)
            self.assertIn("tarnished brass", user)
            self.assertIn("brass lantern", user)

    def test_refine_generator_aware(self):
        calls, fake = self._capture("refined text here")
        with mock.patch.object(prompts, "http_json_post", fake):
            prompts.refine_prompt("desc", "prev", {"accuracy": 5})
            prompts.refine_prompt("desc", "prev", {"accuracy": 5}, generator=FLUX)
        self.assertEqual(calls[0][1]["messages"][0]["content"], prompts.REFINE_SYSTEM)
        self.assertEqual(calls[1][1]["messages"][0]["content"], prompts.REFINE_SYSTEM_FLUX)
        self.assertIn("Previous SDXL prompt", calls[0][1]["messages"][1]["content"])
        self.assertIn("Previous FLUX.2 prompt", calls[1][1]["messages"][1]["content"])

    def test_refine_message_backward_compatible(self):
        msg = prompts.build_refine_message("d", "p", None, "")
        self.assertIn("Previous SDXL prompt", msg)

    def test_cap_flux_prompt_is_generous(self):
        text = " ".join(["word"] * 150)
        self.assertEqual(prompts.cap_flux_prompt(text), text)
        huge = " ".join(["word"] * 500)
        self.assertLessEqual(len(prompts.cap_flux_prompt(huge).split()), 220)

    def test_generate_concepts_parses_fenced_json(self):
        reply = "```json\n" + json.dumps([
            {"id": "Lantern Monk!", "name": "Lantern Monk", "category": "character",
             "description": "A monk", "colors": ["oxblood crimson", "brass", "cyan"],
             "materials": "brass", "silhouette_pose": "stooped", "features_parts": "mask",
             "props_motifs": "lantern"},
            {"name": "Lantern Monk", "description": "Another"},
        ]) + "\n```"
        calls, fake = self._capture(reply)
        with mock.patch.object(prompts, "http_json_post", fake):
            out = prompts.generate_concepts("monks", "character", 2, base_url="http://example:1")
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["id"], "lantern_monk")
        self.assertEqual(out[1]["id"], "lantern_monk_2")
        self.assertEqual(out[0]["colors"]["primary"], "oxblood crimson")
        self.assertTrue(calls[0][0].startswith("http://example:1/"))
        self.assertEqual(calls[0][1]["chat_template_kwargs"], {"enable_thinking": False})

    def test_enrich_concept_merges(self):
        reply = json.dumps({"description": "Enriched desc", "colors": {"primary": "umber"},
                            "materials": "cord", "silhouette_pose": "pear", "features_parts": "cap",
                            "props_motifs": "flute"})
        _, fake = self._capture(reply)
        with mock.patch.object(prompts, "http_json_post", fake):
            out = prompts.enrich_concept({"id": "mc", "name": "Mycelial Cantor", "description": "old"})
        self.assertEqual(out["id"], "mc")
        self.assertEqual(out["name"], "Mycelial Cantor")
        self.assertEqual(out["description"], "Enriched desc")
        self.assertEqual(out["props_motifs"], "flute")

    def test_refine_to_concept_uses_critique_and_note(self):
        reply = json.dumps({"description": "Refined priest", "colors": {"primary": "bone-white"},
                            "materials": "mycelium cord", "silhouette_pose": "hunched",
                            "features_parts": "slit cap", "props_motifs": "spore cloud"})
        calls, fake = self._capture(reply)
        inst = {"base_id": "mycelial_cantor", "name": "Mycelial Cantor", "description": "fungal priest",
                "prompt": "mushroom priest, pale", "user_note": "make the halo smoky"}
        qa = {"accuracy": 4, "overall": 5.5, "notes": "missing spore cloud, too many copies"}
        with mock.patch.object(prompts, "http_json_post", fake):
            out = prompts.refine_to_concept(inst, qa)
        user = calls[0][1]["messages"][1]["content"]
        self.assertIn("missing spore cloud", user)
        self.assertIn("make the halo smoky", user)
        self.assertIn("mushroom priest, pale", user)
        self.assertEqual(calls[0][1]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(out["description"], "Refined priest")
        self.assertEqual(out["name"], "Mycelial Cantor")
        self.assertEqual(out["props_motifs"], "spore cloud")


class RunnerPromptPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = Path(self.tmp.name) / "runs"
        self.mgr = runner.RunManager(self.runs)

    def tearDown(self):
        self.tmp.cleanup()

    def _prep(self, entries, generator, rewrite=False, mode="batch"):
        src = Path(self.tmp.name) / "src.json"
        src.write_text(json.dumps(entries), encoding="utf-8")
        run_dir = self.runs / ("r_" + generator + "_" + mode + str(rewrite))
        run_dir.mkdir(parents=True, exist_ok=True)
        self.mgr.state = {"run_id": run_dir.name, "stage": "idle", "log": [], "rewrite": rewrite,
                          "generator": generator, "size": [64, 64], "variants": 1,
                          "llm_target": "monolith", "llm_url": "http://127.0.0.1:9", "mode": mode}
        self.mgr._log.clear()
        with mock.patch.object(runner.prompts, "llama_is_up", lambda timeout=3.0, base_url=None: False):
            if mode == "refine":
                self.mgr._refine_entries = entries
            out = self.mgr._prepare(str(src), run_dir)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        saved = json.loads((run_dir / "entries.json").read_text(encoding="utf-8"))
        return out, manifest, saved

    def test_sdxl_keeps_clip_trim(self):
        entries = [{"id": "long_one", "name": "Long", "category": "class", "sdxl_prompt": LONG_FLUX}]
        out, manifest, saved = self._prep(entries, "sdxl")
        self.assertEqual(out[0]["sdxl_prompt"], clip_trim.trim_prompt(LONG_FLUX.replace("\n", " ")))
        self.assertLess(len(out[0]["sdxl_prompt"]), len(LONG_FLUX) / 2)

    def test_flux_skips_clip_trim(self):
        entries = [{"id": "long_one", "name": "Long", "category": "class", "sdxl_prompt": LONG_FLUX}]
        out, manifest, saved = self._prep(entries, FLUX)
        self.assertGreater(len(out[0]["sdxl_prompt"]), len(clip_trim.trim_prompt(LONG_FLUX)) + 100)
        self.assertEqual(manifest["items"][0]["desc"], out[0]["sdxl_prompt"])
        self.assertEqual(saved[0]["flux_prompt"], out[0]["sdxl_prompt"])
        self.assertEqual(saved[0]["prompt_generator"], FLUX)

    def test_flux_uses_preoptimized_flux_prompt_when_rewrite_off(self):
        entries = [{"id": "c1", "name": "C", "category": "class", "sdxl_prompt": "short sdxl",
                    "flux_prompt": "A rich pre-optimized FLUX description, deep oxblood crimson cloak."}]
        out, manifest, _ = self._prep(entries, FLUX, rewrite=False)
        self.assertEqual(manifest["items"][0]["desc"],
                         "A rich pre-optimized FLUX description, deep oxblood crimson cloak.")

    def test_flux_rewrite_calls_flux_generator(self):
        entries = [{"id": "c1", "name": "C", "category": "class", "description": "a priest",
                    "sdxl_prompt": "priest", "colors": {"primary": "umber"}}]
        seen = []

        def fake_rw(text, timeout=90.0, base_url=None, generator="sdxl", structured_spec=None):
            seen.append((generator, structured_spec))
            return "Rich FLUX rewrite, pale bone mask."
        src = Path(self.tmp.name) / "s.json"
        src.write_text(json.dumps(entries), encoding="utf-8")
        rd = self.runs / "rw"
        rd.mkdir()
        self.mgr.state = {"run_id": "rw", "stage": "idle", "log": [], "rewrite": True,
                          "generator": FLUX, "size": [64, 64], "variants": 1,
                          "llm_target": "monolith", "llm_url": "http://127.0.0.1:9", "mode": "batch"}
        with mock.patch.object(runner.prompts, "llama_is_up", lambda timeout=3.0, base_url=None: True), \
                mock.patch.object(runner.prompts, "rewrite_prompt", fake_rw):
            out = self.mgr._prepare(str(src), rd)
        self.assertEqual(seen[0][0], FLUX)
        self.assertEqual(seen[0][1]["colors"], {"primary": "umber"})
        self.assertEqual(out[0]["sdxl_prompt"], "Rich FLUX rewrite, pale bone mask.")

    def test_flux_refinement_skips_clip_trim(self):
        entries = [{"id": "mc_g2_0", "name": "MC", "category": "class", "description": "priest",
                    "sdxl_prompt": LONG_FLUX, "previous_prompt": LONG_FLUX, "generation": 2}]
        out, manifest, _ = self._prep(entries, FLUX, mode="refine")
        self.assertGreater(len(out[0]["sdxl_prompt"]), len(clip_trim.trim_prompt(LONG_FLUX)) + 100)
        out2, _, _ = self._prep(entries, "sdxl", mode="refine")
        self.assertEqual(out2[0]["sdxl_prompt"], clip_trim.trim_prompt(LONG_FLUX))

    def test_manifest_builder_default_unchanged(self):
        m = manifest_builder.build_manifest([{"id": "a", "category": "item", "sdxl_prompt": "p"}])
        self.assertEqual(m["items"][0]["desc"], "p")


class ConceptStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "harness").mkdir()
        self.store = concepts.ConceptStore(root / "harness" / "concepts.json", export_dir=root)
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def test_crud(self):
        c = self.store.upsert_concept({"name": "Lantern Monk", "description": "monk",
                                       "colors": {"primary": "oxblood"}})
        self.assertEqual(c["id"], "lantern_monk")
        self.assertEqual(c["render_category"], "class")
        c2 = self.store.upsert_concept({"id": "lantern_monk", "materials": "brass"})
        self.assertEqual(c2["description"], "monk")
        self.assertEqual(c2["materials"], "brass")
        self.assertEqual(len(self.store.list_concepts()), 1)
        self.assertTrue(self.store.delete_concept("lantern_monk"))
        self.assertFalse(self.store.delete_concept("lantern_monk"))
        self.assertEqual(self.store.list_concepts(), [])

    def test_clear_all(self):
        self.assertEqual(self.store.clear_all(), 0)
        self.store.upsert_concept({"name": "A", "description": "a"})
        self.store.upsert_concept({"name": "B", "description": "b"})
        self.assertEqual(self.store.clear_all(), 2)
        self.assertEqual(self.store.list_concepts(), [])
        data = json.loads((self.root / "harness" / "concepts.json").read_text(encoding="utf-8"))
        self.assertEqual(data["concepts"], [])
        # store still usable afterwards
        self.store.upsert_concept({"name": "C", "description": "c"})
        self.assertEqual(len(self.store.list_concepts()), 1)

    def test_import_archetypes_shape_without_duplicates(self):
        src = REPO / "archetypes.json"
        if not src.exists():
            self.skipTest("archetypes.json missing")
        res = self.store.import_from_file(src)
        self.assertEqual(len(res["added"]), 20)
        again = self.store.import_from_file(src)
        self.assertEqual(again["added"], [])
        self.assertEqual(len(again["skipped"]), 20)
        mc = self.store.get("mycelial_cantor")
        self.assertTrue(mc["sdxl_prompt"])
        self.assertTrue(mc["silhouette_pose"])
        self.assertEqual(mc["colors"]["primary"], "bone-white mycelium")

    def test_export_and_render_entries(self):
        self.store.upsert_concept({"id": "pot", "name": "Pot", "category": "prop",
                                   "description": "clay pot", "sdxl_prompt": "clay pot, ochre",
                                   "flux_prompt": "A single ochre clay pot."})
        p = Path(self.store.export_to_json(ids=["pot"]))
        self.assertEqual(p.parent, self.root)
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data[0]["category"], "item")
        self.assertEqual(data[0]["flux_prompt"], "A single ochre clay pot.")
        e = self.store.build_render_entries(["pot"], FLUX)[0]
        self.assertEqual(e["category"], "item")
        self.assertTrue(e["prompt_preoptimized"])
        with self.assertRaises(KeyError):
            self.store.build_render_entries(["nope"], "sdxl")

    def test_optimize_updates_both_prompts(self):
        def fake_rw(text, timeout=90.0, base_url=None, generator="sdxl", structured_spec=None):
            return "flux rich prompt" if prompts.is_flux(generator) else "sdxl, prompt"
        with mock.patch.object(prompts, "rewrite_prompt", fake_rw):
            got = concepts.optimize_concept({"description": "x"}, ("sdxl", "flux"))
        self.assertEqual(got["flux_prompt"], "flux rich prompt")
        self.assertEqual(got["sdxl_prompt"].lower(), "sdxl, prompt")


class FakeManager:
    def __init__(self, runs_dir):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.started = []

    def busy(self):
        return False

    def start(self, source, variants=2, size=(64, 64), rewrite=True, llm_target="local",
              llm_url=None, generator=None):
        self.started.append({"source": source, "rewrite": rewrite, "generator": generator})
        return "20990101_000001"


class ConceptApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.harness = root / "harness"
        self.runs = self.harness / "runs"
        self.runs.mkdir(parents=True)
        self.mgr = FakeManager(self.runs)
        self.httpd = server.make_server("127.0.0.1", 0, runs_dir=self.runs, manager=self.mgr,
                                       uploads_dir=self.harness / "uploads")
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = json.dumps(body).encode() if body is not None else None
        conn.request(method, path, body=data, headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        payload = json.loads(r.read().decode() or "{}")
        conn.close()
        return r.status, payload

    def test_crud_endpoints(self):
        st, d = self.req("GET", "/api/concepts")
        self.assertEqual((st, d["concepts"]), (200, []))
        st, d = self.req("POST", "/api/concepts", {"name": "Bog Witch", "description": "witch"})
        self.assertEqual(st, 200)
        self.assertEqual(d["concept"]["id"], "bog_witch")
        st, d = self.req("GET", "/api/concepts")
        self.assertEqual(d["count"], 1)
        st, d = self.req("DELETE", "/api/concepts/bog_witch")
        self.assertEqual(st, 200)
        st, d = self.req("DELETE", "/api/concepts/bog_witch")
        self.assertEqual(st, 404)

    def test_import_generate_enrich_optimize_render_export(self):
        src = REPO / "tiers_test.json"
        if src.exists():
            st, d = self.req("POST", "/api/concepts/import", {"path": str(src)})
            self.assertEqual(st, 200)
            self.assertGreater(len(d["added"]), 0)
        gen = json.dumps([{"name": "Ash Scribe", "description": "scribe", "colors": {"primary": "ash grey"}}])
        enrich = json.dumps({"description": "enriched scribe", "materials": "parchment"})

        def fake_post(url, payload, timeout=120.0):
            sysmsg = payload["messages"][0]["content"]
            if sysmsg == prompts.CONCEPT_JSON_SYSTEM:
                user = payload["messages"][1]["content"]
                return chat_reply(enrich if "Existing concept" in user else gen)
            if sysmsg == prompts.REWRITE_SYSTEM_FLUX:
                return chat_reply("FLUX optimized ash scribe")
            return chat_reply("sdxl, optimized, ash scribe")
        with mock.patch.object(prompts, "http_json_post", fake_post):
            st, d = self.req("POST", "/api/concepts/generate", {"brief": "scribes", "count": 1})
            self.assertEqual(st, 200)
            cid = d["concepts"][0]["id"]
            self.assertEqual(cid, "ash_scribe")
            st, d = self.req("POST", "/api/concepts/enrich", {"ids": [cid]})
            self.assertEqual(st, 200)
            self.assertEqual(d["concepts"][0]["materials"], "parchment")
            st, d = self.req("POST", "/api/concepts/optimize", {"ids": [cid]})
            self.assertEqual(st, 200)
            c = d["concepts"][0]
            self.assertEqual(c["flux_prompt"], "FLUX optimized ash scribe")
            self.assertIn("optimized", c["sdxl_prompt"])
        st, d = self.req("POST", "/api/concepts/render", {"ids": [cid], "generator": FLUX})
        self.assertEqual(st, 200)
        self.assertFalse(d["rewrite"])
        written = json.loads(Path(self.mgr.started[-1]["source"]).read_text(encoding="utf-8"))
        self.assertEqual(written[0]["flux_prompt"], "FLUX optimized ash scribe")
        self.assertEqual(self.mgr.started[-1]["generator"], FLUX)
        st, d = self.req("POST", "/api/concepts/export", {"ids": [cid]})
        self.assertEqual(st, 200)
        self.assertTrue(Path(d["path"]).exists())
        self.assertEqual(Path(d["path"]).parent, self.harness.parent)

    def test_from_loop_creates_refined_concepts(self):
        pool = {"instances": [
            {"instance_id": "r1:mycelial_cantor_v0", "short_id": "SP-A7D146", "base_id": "mycelial_cantor",
             "name": "Mycelial Cantor", "category": "class", "status": "loop",
             "description": "fungal priest", "prompt": "mushroom priest", "user_note": "smoky halo",
             "scores": {"accuracy": 5, "notes": "missing spore cloud"}},
            {"instance_id": "r1:other_v0", "short_id": "SP-000001", "base_id": "other",
             "name": "Other", "category": "item", "status": "final", "description": "other"},
        ]}
        refined = json.dumps({"description": "refined priest", "colors": {"primary": "bone-white"},
                              "materials": "cord", "silhouette_pose": "hunched",
                              "features_parts": "cap", "props_motifs": "spore cloud"})
        seen = []

        def fake_post(url, payload, timeout=120.0):
            sysmsg = payload["messages"][0]["content"]
            seen.append(payload["messages"][1]["content"])
            if sysmsg == prompts.CONCEPT_JSON_SYSTEM:
                return chat_reply(refined)
            return chat_reply("optimized prompt")
        store = mock.Mock()
        store.get_pool.return_value = pool
        with mock.patch.object(prompts, "http_json_post", fake_post), \
                mock.patch.object(server.lineage, "get_store", lambda runs_dir: store):
            st, d = self.req("POST", "/api/concepts/from-loop", {})
            self.assertEqual(st, 200, d)
            self.assertEqual(d["count"], 1)
            c = d["concepts"][0]
            self.assertEqual(c["id"], "mycelial_cantor_refined_sp-a7d146")
            self.assertEqual(c["from_short_id"], "SP-A7D146")
            self.assertEqual(c["from_instance_id"], "r1:mycelial_cantor_v0")
            self.assertEqual(c["qa_summary"]["notes"], "missing spore cloud")
            self.assertEqual(c["description"], "refined priest")
            self.assertTrue(c["sdxl_prompt"])
            self.assertTrue(c["flux_prompt"])
            self.assertTrue(any("missing spore cloud" in s for s in seen))
            st, d = self.req("POST", "/api/concepts/from-loop", {"instance_ids": ["SP-000001"],
                                                               "also_optimize_prompts": False})
            self.assertEqual(st, 200, d)
            self.assertEqual(d["concepts"][0]["id"], "other_refined_sp-000001")
            self.assertEqual(d["concepts"][0]["sdxl_prompt"], "")
            st, d = self.req("POST", "/api/concepts/from-loop", {"instance_ids": ["nope"]})
            self.assertEqual(st, 404)
        st, d = self.req("GET", "/api/concepts")
        self.assertEqual(d["count"], 2)

    def test_clear_all_endpoints(self):
        for name in ("Bog Witch", "Lantern Monk", "Clay Pot"):
            st, _ = self.req("POST", "/api/concepts", {"name": name, "description": name})
            self.assertEqual(st, 200)
        st, d = self.req("POST", "/api/concepts/clear")
        self.assertEqual(st, 200, d)
        self.assertEqual(d, {"ok": True, "cleared": 3, "concepts": []})
        st, d = self.req("GET", "/api/concepts")
        self.assertEqual((st, d["count"]), (200, 0))
        st, _ = self.req("POST", "/api/concepts", {"name": "Again", "description": "x"})
        self.assertEqual(st, 200)
        st, d = self.req("DELETE", "/api/concepts")
        self.assertEqual(st, 200, d)
        self.assertEqual(d, {"ok": True, "cleared": 1, "concepts": []})
        st, d = self.req("DELETE", "/api/concepts")
        self.assertEqual((st, d["cleared"]), (200, 0))


if __name__ == "__main__":
    unittest.main()
