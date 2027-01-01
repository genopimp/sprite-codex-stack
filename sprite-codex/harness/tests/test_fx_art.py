# -*- coding: utf-8 -*-
"""FX6: art pieces tests - slots, assignment, picking and generation jobs.

Calls fx_api.handle and the fx_art/fx_artgen modules directly against a
temp fake game repo. The generator and the QA scorer are fakes: no
generation, no network, no ComfyUI or llama-server process.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import fx_api  # noqa: E402
import fx_art  # noqa: E402
import fx_artgen  # noqa: E402
import fx_store  # noqa: E402
import qa  # noqa: E402

SPEC = {
    "schema_version": 1,
    "id": "power.align_strike",
    "name": "Align Strike",
    "seed": True,
    "duration_budget_ms": 200,
    "time_scale": 1.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0,
         "duration_ms": 120, "mode": "sprite", "sprite_art": "fx.bolt"},
        {"id": "hit", "kind": "impact", "start_ms": 120,
         "duration_ms": 80, "flipbook_art": "fx.burst", "frame_count": 4},
        {"id": "scorch", "kind": "residue", "start_ms": 120,
         "duration_ms": 10, "art": "fx.scorch"},
    ],
}


def make_png(path, size=(16, 16), color=(200, 60, 60, 255)):
    from PIL import Image
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path)
    return path


def fake_generator(calls=None, gate=None):
    """Writes a PNG (optionally waiting on a gate first); records calls."""
    def gen(prompt, seed, out_path, size):
        if calls is not None:
            calls.append({"prompt": prompt, "seed": seed,
                          "size": tuple(size)})
        if gate is not None:
            gate.wait(5)
        make_png(out_path, size=size)
        return str(out_path)
    return gen


def fake_scorer(overall_seq):
    """Returns the queued overall scores; pass_flag from the 6.0 bar."""
    seq = list(overall_seq)

    def scorer(description, image_path):
        overall = seq.pop(0) if seq else (seq[-1] if seq else 0.0)
        return {"overall": overall,
                "pass_flag": overall >= qa.PASS_THRESHOLD, "notes": "fake"}
    return scorer


class FxArtTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxart_test_"))
        self.game = self.tmp / "game"
        fx_dir = self.game / "data" / "themes" / "cancellith" / "fx"
        fx_dir.mkdir(parents=True)
        (fx_dir / "power.align_strike.json").write_text(
            json.dumps(SPEC), encoding="utf-8")
        # theme art ships only the burst flipbook
        theme_art = fx_dir / "art"
        theme_art.mkdir()
        make_png(theme_art / "fx.burst.png", color=(60, 200, 60, 255))
        # a game asset the user can pick from
        make_png(self.game / "assets" / "weapons" / "orb.png",
                 color=(60, 60, 200, 255))
        settings = self.tmp / "fx_settings.json"
        settings.write_text(json.dumps(
            {"game_repo": str(self.game), "theme": "cancellith"}),
            encoding="utf-8")
        self.store = fx_store.FxStore(settings_path=settings,
                                      work_root=self.tmp / "fx_work")
        self.gen_calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def use_fake_artgen(self, scorer_seq, gate=None, calls=None):
        """Install an ArtGenerator with fake generator + scorer on the store."""
        gen = fx_artgen.ArtGenerator(
            self.store,
            generator=fake_generator(calls=calls if calls is not None
                                     else self.gen_calls, gate=gate),
            scorer=fake_scorer(scorer_seq))
        self.store._artgen = gen
        return gen

    def call(self, method, action, **body):
        body.setdefault("id", "power.align_strike")
        if method == "GET":
            query = {k: [str(v)] for k, v in body.items()}
            return fx_api.handle(self.store, "GET", "/api/fx/" + action,
                                 query=query)
        return fx_api.handle(self.store, "POST", "/api/fx/" + action,
                             body=body)

    def open_first(self):
        status, data = self.call("POST", "open")
        self.assertEqual(status, 200, data)
        return data

    def last_job(self):
        return self.store.artgen.jobs[-1]

    def art_file(self, art_id):
        return (self.store.work_dir("power.align_strike") / "art"
                / f"{art_id}.png")


class TestArtSlots(FxArtTestBase):
    def test_slots_lists_referenced_art_ids(self):
        self.open_first()
        status, data = self.call("GET", "art_slots")
        self.assertEqual(status, 200, data)
        self.assertEqual([s["art_id"] for s in data["slots"]],
                         ["fx.bolt", "fx.burst", "fx.scorch"])
        # nothing chosen yet: the burst still resolves through theme art
        self.assertFalse(data["slots"][0]["assigned"])
        self.assertTrue(data["slots"][1]["assigned"])
        self.assertEqual(data["slots"][1]["source"], "theme")

    def test_unknown_effect_is_404(self):
        status, data = self.call("GET", "art_slots", id="power.nope")
        self.assertEqual(status, 404)
        self.assertIn("error", data)


class TestArtAssign(FxArtTestBase):
    def test_assign_from_absolute_path(self):
        self.open_first()
        src = make_png(self.tmp / "incoming" / "bolt.png",
                       color=(200, 200, 60, 255))
        status, data = self.call("POST", "art_assign", art="fx.bolt",
                                 path=str(src), prompt="a golden bolt")
        self.assertEqual(status, 200, data)
        dest = self.art_file("fx.bolt")
        self.assertTrue(dest.is_file())
        self.assertEqual(data["path"], str(dest))
        # the prompt is recorded so the still can be regenerated
        meta = fx_art.read_meta(self.store, "power.align_strike", "fx.bolt")
        self.assertEqual(meta["prompt"], "a golden bolt")
        self.assertEqual(meta["chosen_by"], "assigned")
        # the slot is now assigned from the working folder and the canvas
        # preview data resolves its URL
        status, slots = self.call("GET", "art_slots")
        bolt = slots["slots"][0]
        self.assertTrue(bolt["assigned"])
        self.assertEqual(bolt["source"], "working")
        self.assertIsNotNone(bolt["url"])
        status, pv = self.call("GET", "preview_data")
        self.assertEqual(status, 200)
        self.assertIsNotNone(pv["art"]["fx.bolt"])

    def test_assign_rejects_non_png(self):
        self.open_first()
        junk = self.tmp / "junk.png"
        junk.write_bytes(b"not a png at all")
        status, data = self.call("POST", "art_assign", art="fx.bolt",
                                 path=str(junk))
        self.assertEqual(status, 400)
        self.assertIn("PNG", data["error"])

    def test_assign_rejects_missing_or_relative_path(self):
        self.open_first()
        status, _ = self.call("POST", "art_assign", art="fx.bolt",
                              path=str(self.tmp / "gone.png"))
        self.assertEqual(status, 400)
        status, data = self.call("POST", "art_assign", art="fx.bolt",
                                 path="relative.png")
        self.assertEqual(status, 400)
        self.assertIn("absolute", data["error"])

    def test_assign_rejects_bad_art_id(self):
        self.open_first()
        src = make_png(self.tmp / "ok.png")
        status, data = self.call("POST", "art_assign", art="../evil",
                                 path=str(src))
        self.assertEqual(status, 400)

    def test_clear_art(self):
        self.open_first()
        src = make_png(self.tmp / "bolt.png")
        self.call("POST", "art_assign", art="fx.bolt", path=str(src))
        status, data = self.call("POST", "art_clear", art="fx.bolt")
        self.assertEqual(status, 200, data)
        self.assertTrue(data["removed"])
        status, slots = self.call("GET", "art_slots")
        self.assertFalse(slots["slots"][0]["assigned"])


class TestArtPick(FxArtTestBase):
    def test_list_assets_finds_game_and_theme_pngs(self):
        status, data = self.call("GET", "art_assets")
        self.assertEqual(status, 200, data)
        refs = {a["ref"] for a in data["assets"]}
        self.assertIn("assets/weapons/orb.png", refs)
        self.assertIn("theme_art/fx.burst.png", refs)

    def test_pick_theme_asset_into_working_art(self):
        self.open_first()
        status, data = self.call("POST", "art_pick", art="fx.burst",
                                 asset="theme_art/fx.burst.png")
        self.assertEqual(status, 200, data)
        self.assertTrue(self.art_file("fx.burst").is_file())
        meta = fx_art.read_meta(self.store, "power.align_strike", "fx.burst")
        self.assertEqual(meta["chosen_by"], "picked")
        status, slots = self.call("GET", "art_slots")
        burst = slots["slots"][1]
        self.assertEqual(burst["source"], "working")

    def test_pick_rejects_path_escape(self):
        self.open_first()
        for ref in ("theme_art/../../evil.png", "assets/..", "nope/x.png",
                    "uploads/../../secret.png"):
            status, data = self.call("POST", "art_pick", art="fx.bolt",
                                     asset=ref)
            self.assertEqual(status, 400, ref)
            self.assertIn("error", data)


class TestArtGenerate(FxArtTestBase):
    def test_generate_passes_on_first_attempt(self):
        self.open_first()
        self.use_fake_artgen([7.5])
        status, data = self.call("POST", "art_generate", art="fx.bolt",
                                 prompt="a golden bolt", seed=777)
        self.assertEqual(status, 200, data)
        job = self.last_job().wait(10)
        self.assertEqual(job["status"], "done")
        self.assertTrue(job["passed"])
        self.assertEqual(job["progress"], 100)
        # exactly one generation: it passed the 6.0 bar
        self.assertEqual(len(self.gen_calls), 1)
        self.assertEqual(self.gen_calls[0]["prompt"], "a golden bolt")
        self.assertEqual(self.gen_calls[0]["seed"], 777)
        # the still is assigned to the art id with its prompt recorded
        self.assertTrue(self.art_file("fx.bolt").is_file())
        meta = fx_art.read_meta(self.store, "power.align_strike", "fx.bolt")
        self.assertEqual(meta["prompt"], "a golden bolt")
        self.assertEqual(meta["generator"], "comfyui_flux2_klein")
        self.assertEqual(meta["seed"], 777)
        self.assertEqual(meta["qa"]["overall"], 7.5)
        self.assertTrue(meta["qa"]["pass_flag"])
        self.assertEqual(meta["chosen_by"], "generated")
        # drafts are cleaned up after the job
        drafts = (self.store.work_dir("power.align_strike") / "art"
                  / "drafts")
        self.assertFalse(list(drafts.glob("fx.bolt_a*.png")))

    def test_generate_reprompts_and_regenerates_below_threshold(self):
        self.open_first()
        self.use_fake_artgen([3.0, 8.0])
        self.call("POST", "art_generate", art="fx.bolt",
                  prompt="a golden bolt", attempts=3)
        job = self.last_job().wait(10)
        self.assertEqual(job["status"], "done")
        self.assertTrue(job["passed"])
        self.assertEqual(len(self.gen_calls), 2)
        first, second = self.gen_calls
        self.assertNotEqual(second["prompt"], first["prompt"])
        self.assertTrue(second["prompt"].startswith("a golden bolt"))
        # both attempts are recorded in the meta for transparency
        meta = fx_art.read_meta(self.store, "power.align_strike", "fx.bolt")
        self.assertEqual(len(meta["attempts"]), 2)
        self.assertFalse(meta["attempts"][0]["passed"])
        self.assertTrue(meta["attempts"][1]["passed"])

    def test_generate_exhausted_assigns_best_still(self):
        self.open_first()
        self.use_fake_artgen([2.0, 5.5, 4.0])
        self.call("POST", "art_generate", art="fx.bolt",
                  prompt="a golden bolt", attempts=3)
        job = self.last_job().wait(10)
        self.assertEqual(job["status"], "done")
        self.assertFalse(job["passed"])
        self.assertEqual(len(self.gen_calls), 3)
        meta = fx_art.read_meta(self.store, "power.align_strike", "fx.bolt")
        # the best of the three (5.5) is the one assigned
        self.assertEqual(meta["qa"]["overall"], 5.5)
        self.assertFalse(meta["qa"]["pass_flag"])
        self.assertTrue(self.art_file("fx.bolt").is_file())

    def test_pass_flag_defaults_to_threshold(self):
        # a scorer that only reports the overall number: 6.0+ passes
        self.open_first()

        def scorer(desc, path):
            return {"overall": qa.PASS_THRESHOLD}
        gen = fx_artgen.ArtGenerator(
            self.store,
            generator=fake_generator(calls=self.gen_calls), scorer=scorer)
        self.store._artgen = gen
        self.call("POST", "art_generate", art="fx.bolt", prompt="p")
        job = self.last_job().wait(10)
        self.assertTrue(job["passed"])

    def test_generator_failure_marks_job_failed(self):
        self.open_first()

        def bad_gen(prompt, seed, out_path, size):
            raise RuntimeError("comfy is offline")
        gen = fx_artgen.ArtGenerator(self.store, generator=bad_gen,
                                     scorer=fake_scorer([9.0]))
        self.store._artgen = gen
        self.call("POST", "art_generate", art="fx.bolt", prompt="p")
        job = self.last_job().wait(10)
        self.assertEqual(job["status"], "failed")
        self.assertIn("comfy is offline", job["error"])
        self.assertFalse(self.art_file("fx.bolt").is_file())

    def test_generate_needs_a_prompt(self):
        self.open_first()
        self.use_fake_artgen([7.0])
        status, data = self.call("POST", "art_generate", art="fx.bolt")
        self.assertEqual(status, 400)
        self.assertIn("prompt", data["error"])

    def test_regenerate_uses_recorded_prompt(self):
        self.open_first()
        self.use_fake_artgen([7.0, 7.0])
        self.call("POST", "art_generate", art="fx.bolt",
                  prompt="a golden bolt")
        self.last_job().wait(10)
        # no prompt given: the recorded one is reused
        status, data = self.call("POST", "art_generate", art="fx.bolt")
        self.assertEqual(status, 200, data)
        job = self.last_job().wait(10)
        self.assertEqual(job["status"], "done")
        self.assertEqual(self.gen_calls[-1]["prompt"], "a golden bolt")

    def test_job_runs_in_background_and_reports_progress(self):
        self.open_first()
        gate = threading.Event()
        self.use_fake_artgen([7.0], gate=gate)
        status, data = self.call("POST", "art_generate", art="fx.bolt",
                                 prompt="p")
        self.assertEqual(status, 200, data)
        # start() returned while the generator is still gated: editing is
        # never blocked by a running job
        self.assertIn(data["status"], ("queued", "running"))
        self.assertLess(data["progress"], 100)
        status, jobs = self.call("GET", "art_jobs", art="fx.bolt")
        self.assertEqual(status, 200)
        self.assertEqual(jobs["jobs"][0]["job_id"], data["job_id"])
        gate.set()
        job = self.last_job().wait(10)
        self.assertEqual(job["status"], "done")

    def test_generate_unknown_effect_is_404(self):
        self.use_fake_artgen([7.0])
        status, data = self.call("POST", "art_generate", id="power.nope",
                                 art="fx.bolt", prompt="p")
        self.assertEqual(status, 404)

    def test_reprompt_is_deterministic_and_adds_guidance(self):
        p1 = fx_artgen.reprompt("a bolt", 1)
        p2 = fx_artgen.reprompt("a bolt", 2)
        self.assertTrue(p1.startswith("a bolt"))
        self.assertNotEqual(p1, p2)
        self.assertEqual(fx_artgen.reprompt(p1, 1), p1)  # idempotent


class TestFramesBuild(FxArtTestBase):
    def test_build_strip_from_assigned_still(self):
        self.open_first()
        src = make_png(self.tmp / "bolt.png", size=(32, 32))
        self.call("POST", "art_assign", art="fx.bolt", path=str(src))
        status, data = self.call("POST", "frames_build", art="fx.bolt",
                                 kind="scale", frames=4, size=16)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["art_id"], "fx.bolt__strip_scale_4_16x16")
        self.assertEqual(data["size"], [64, 16])  # 4 frames x 16 px wide
        self.assertFalse(data["sheet"])
        self.assertTrue(self.art_file(data["art_id"]).is_file())
        from PIL import Image
        with Image.open(data["path"]) as img:
            self.assertEqual(img.size, (64, 16))
            self.assertEqual(img.mode, "RGBA")

    def test_build_sheet_with_cols(self):
        self.open_first()
        src = make_png(self.tmp / "burst.png", size=(32, 32))
        self.call("POST", "art_assign", art="fx.burst", path=str(src))
        status, data = self.call("POST", "frames_build", art="fx.burst",
                                 kind="fade", frames=6, size=8, cols=3)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["sheet"])
        self.assertEqual(data["cols"], 3)
        self.assertEqual(data["size"], [24, 16])  # 3 cols x 8, 2 rows x 8
        self.assertTrue(self.art_file(data["art_id"]).is_file())

    def test_each_kind_builds(self):
        self.open_first()
        src = make_png(self.tmp / "scorch.png", size=(16, 16))
        self.call("POST", "art_assign", art="fx.scorch", path=str(src))
        for kind in ("scale", "rotate", "fade", "dissolve", "tint"):
            status, data = self.call("POST", "frames_build", art="fx.scorch",
                                     kind=kind, frames=3, size=8)
            self.assertEqual(status, 200, (kind, data))
            self.assertTrue(Path(data["path"]).is_file())

    def test_build_rejects_unknown_kind_and_bad_count(self):
        self.open_first()
        src = make_png(self.tmp / "bolt.png", size=(16, 16))
        self.call("POST", "art_assign", art="fx.bolt", path=str(src))
        status, data = self.call("POST", "frames_build", art="fx.bolt",
                                 kind="spiral", frames=4)
        self.assertEqual(status, 400)
        self.assertIn("kind", data["error"])
        status, data = self.call("POST", "frames_build", art="fx.bolt",
                                 kind="scale", frames=0)
        self.assertEqual(status, 400)
        status, data = self.call("POST", "frames_build", art="fx.bolt",
                                 kind="scale", frames=100)
        self.assertEqual(status, 400)

    def test_build_without_a_still_is_rejected(self):
        self.open_first()
        status, data = self.call("POST", "frames_build", art="fx.bolt",
                                 kind="scale", frames=4)
        self.assertEqual(status, 400)
        self.assertIn("no PNG", data["error"])

    def test_build_unknown_effect_is_404(self):
        status, data = self.call("POST", "frames_build", id="power.nope",
                                 art="fx.bolt", kind="scale")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()