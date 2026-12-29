# -*- coding: utf-8 -*-
"""SH3: per-entry tile and backdrop mode.

Post-processing (tile downscale / backdrop centre-crop), the opaque prompt
wrapper, manifest carry-through, the SDXL raw-frame re-derive and the
opaque QA rubric. Fakes only: no ComfyUI launch, no llama-server, no GPU.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import comfy_backend  # noqa: E402
import manifest_builder  # noqa: E402
import qa  # noqa: E402
import runner  # noqa: E402
from test_comfy_backend import MockComfy, RunBase  # noqa: E402


def gradient_png(size=(512, 512)) -> bytes:
    """Deterministic non-flat test frame."""
    w, h = size
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    ys, xs = np.mgrid[0:h, 0:w]
    arr[:, :, 0] = (xs * 255) // max(w - 1, 1)
    arr[:, :, 1] = (ys * 255) // max(h - 1, 1)
    arr[:, :, 2] = ((xs + ys) * 255) // max(w + h - 2, 1)
    img = Image.fromarray(arr, "RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def raw_gradient(size=(512, 512)) -> Image.Image:
    return Image.open(io.BytesIO(gradient_png(size)))


class TestRenderModeHelpers(unittest.TestCase):
    def test_is_tile_render_mode(self):
        self.assertTrue(comfy_backend.is_tile_render_mode("opaque_full_bleed_tile"))
        self.assertTrue(comfy_backend.is_tile_render_mode("opaque_full_frame"))
        self.assertFalse(comfy_backend.is_tile_render_mode("transparent_cutout"))
        self.assertFalse(comfy_backend.is_tile_render_mode(None))
        self.assertFalse(comfy_backend.is_tile_render_mode(""))
        self.assertFalse(comfy_backend.is_tile_render_mode("weird_mode"))


class TestTilePostprocess(unittest.TestCase):
    def test_tile_is_full_frame_nearest_downscale_and_opaque(self):
        raw = raw_gradient()
        tile = comfy_backend.postprocess_tile(raw, (64, 64))
        self.assertEqual(tile.size, (64, 64))
        self.assertEqual(tile.mode, "RGBA")
        arr = np.asarray(tile)
        self.assertTrue((arr[:, :, 3] == 255).all(), "tile must be fully opaque")
        expected = np.asarray(raw.convert("RGB").resize((64, 64), Image.Resampling.NEAREST))
        self.assertTrue(np.array_equal(arr[:, :, :3], expected))

    def test_backdrop_is_centre_crop_to_16_9_then_downscale(self):
        raw = raw_gradient()  # square 512x512
        img, crop = comfy_backend.postprocess_backdrop(raw, (256, 144))
        self.assertEqual(img.size, (256, 144))
        arr = np.asarray(img)
        self.assertTrue((arr[:, :, 3] == 255).all(), "backdrop must be fully opaque")
        # equal strips removed from top and bottom: (512-288)/2 = 112 each
        self.assertEqual(crop["box"], [0, 112, 512, 400])
        self.assertEqual(crop["source"], [512, 512])
        expected = np.asarray(raw.convert("RGB").crop((0, 112, 512, 400))
                              .resize((256, 144), Image.Resampling.NEAREST))
        self.assertTrue(np.array_equal(arr[:, :, :3], expected))

    def test_backdrop_never_stretches(self):
        # a square source keeps the 16:9 target ratio exactly via crop
        img, crop = comfy_backend.postprocess_backdrop(raw_gradient(), (256, 144))
        x0, y0, x1, y1 = crop["box"]
        self.assertAlmostEqual((x1 - x0) / (y1 - y0), 256 / 144, places=6)
        self.assertEqual(y0, 512 - y1)  # equal strips top and bottom

    def test_cutout_path_unchanged(self):
        # transparent_cutout / no render_mode still run the classic chain
        raw = raw_gradient()
        cut, snapped, banded = comfy_backend.postprocess_sprite(raw, (64, 64))
        cut2 = comfy_backend.remove_background_flood(raw, tol=42.0)
        snapped2 = comfy_backend.snap_to_grid(
            comfy_backend.crop_and_fit(cut2, (64, 64)), (64, 64))
        self.assertEqual(np.asarray(cut).tobytes(), np.asarray(cut2).tobytes())
        self.assertEqual(np.asarray(snapped).tobytes(), np.asarray(snapped2).tobytes())
        alphas = set(np.asarray(snapped)[:, :, 3].ravel().tolist())
        self.assertIn(0, alphas)
        self.assertIn(255, alphas)


class TestPromptWrapper(unittest.TestCase):
    def test_sprite_wrapper_unchanged(self):
        out = comfy_backend.format_flux_prompt("a red knight with a shield")
        self.assertEqual(out, "pixel art sprite, a red knight with a shield, "
                              "game asset, transparent background")

    def test_tile_wrapper_drops_sprite_and_transparency(self):
        out = comfy_backend.format_flux_prompt(
            "flat top-down stone floor tile, edge to edge texture", opaque=True)
        self.assertTrue(out.startswith("pixel art, "))
        self.assertTrue(out.endswith(", game asset"))
        self.assertNotIn("transparent background", out)
        self.assertNotIn("sprite", out)

    def test_tile_wrapper_still_strips_sdxl_boilerplate(self):
        out = comfy_backend.format_flux_prompt(
            "16-bit SNES pixel art, isolated sprite, worn bone plates, "
            "centered on plain mid-grey background", opaque=True)
        self.assertIn("worn bone plates", out)
        self.assertNotIn("mid-grey", out)
        self.assertNotIn("isolated sprite", out)
        self.assertNotIn("transparent", out)


class TestManifestCarriesTileMeta(unittest.TestCase):
    def test_tile_fields_in_manifest_items(self):
        entries = [{
            "id": "floor_a", "category": "item", "slot": "terrain",
            "sdxl_prompt": "stone floor", "name": "Floor A",
            "render_mode": "opaque_full_bleed_tile",
            "asset_kind": "floor_tile", "batch_group": "terrain",
            "size": [64, 64],
        }]
        m = manifest_builder.build_manifest(entries, generator="comfyui_flux2_klein")
        it = m["items"][0]
        self.assertEqual(it["render_mode"], "opaque_full_bleed_tile")
        self.assertEqual(it["asset_kind"], "floor_tile")
        self.assertEqual(it["batch_group"], "terrain")
        self.assertEqual(it["size"], [64, 64])

    def test_plain_entries_have_no_tile_keys(self):
        entries = [{"id": "sword", "category": "weapon",
                    "sdxl_prompt": "a sword", "name": "Sword"}]
        it = manifest_builder.build_manifest(entries)["items"][0]
        self.assertNotIn("render_mode", it)
        self.assertNotIn("asset_kind", it)
        self.assertNotIn("batch_group", it)


class TestRenderSpriteComfyTileModes(unittest.TestCase):
    def setUp(self):
        self.comfy = MockComfy()
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh3_"))

    def tearDown(self):
        self.comfy.close()

    def _render(self, render_mode, size):
        out = self.tmp / "output"
        snapped = out / "snapped" / "item" / "t_v0.png"
        raw_path = out / "raw" / "item" / "t_v0.png"
        meta = comfy_backend.render_sprite_comfy(
            "worn bone floor plates", 3000, snapped, raw_path=raw_path,
            comfy_url=self.comfy.url, size=size,
            workflow=comfy_backend.WORKFLOW_TEMPLATE, render_mode=render_mode)
        return snapped, raw_path, meta

    def test_tile_render_writes_opaque_downscale(self):
        snapped, raw_path, meta = self._render("opaque_full_bleed_tile", (64, 64))
        text = self.comfy.prompts[0]["5"]["inputs"]["text"]
        self.assertTrue(text.startswith("pixel art, "))
        self.assertNotIn("transparent background", text)
        raw = Image.open(raw_path)
        expected = np.asarray(raw.convert("RGB").resize((64, 64), Image.Resampling.NEAREST))
        arr = np.asarray(Image.open(snapped))
        self.assertEqual(arr.shape, (64, 64, 4))
        self.assertTrue((arr[:, :, 3] == 255).all())
        self.assertTrue(np.array_equal(arr[:, :, :3], expected))
        self.assertEqual(meta["render_mode"], "opaque_full_bleed_tile")
        self.assertIsNone(meta["crop"])
        self.assertFalse((self.tmp / "output" / "cutout" / "item" / "t_v0.png").exists())
        self.assertFalse((self.tmp / "output" / "banded" / "item" / "t_v0.png").exists())

    def test_backdrop_render_centre_crops_to_256x144(self):
        snapped, raw_path, meta = self._render("opaque_full_frame", (256, 144))
        raw = Image.open(raw_path)
        expected = np.asarray(raw.convert("RGB").crop((0, 112, 512, 400))
                              .resize((256, 144), Image.Resampling.NEAREST))
        img = Image.open(snapped)
        self.assertEqual(img.size, (256, 144))
        arr = np.asarray(img)
        self.assertTrue((arr[:, :, 3] == 255).all())
        self.assertTrue(np.array_equal(arr[:, :, :3], expected))
        self.assertEqual(meta["crop"]["box"], [0, 112, 512, 400])
        self.assertEqual(meta["render_mode"], "opaque_full_frame")

    def test_cutout_mode_byte_identical_to_default(self):
        # explicit transparent_cutout must not change behaviour at all
        outs = {}
        for mode in (None, "transparent_cutout"):
            out = self.tmp / ("cutout" if mode else "default")
            snapped = out / "snapped" / "item" / "t_v0.png"
            comfy_backend.render_sprite_comfy(
                "a red knight with a shield", 3000, snapped,
                raw_path=out / "raw" / "item" / "t_v0.png",
                comfy_url=self.comfy.url,
                workflow=comfy_backend.WORKFLOW_TEMPLATE, render_mode=mode)
            outs[mode] = (snapped.read_bytes(),
                          (out / "cutout" / "item" / "t_v0.png").read_bytes(),
                          (out / "banded" / "item" / "t_v0.png").read_bytes())
        self.assertEqual(outs[None], outs["transparent_cutout"])
        text = self.comfy.prompts[-1]["5"]["inputs"]["text"]
        self.assertTrue(text.endswith(", game asset, transparent background"))


class TestSdxlRetile(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh3_sdxl_"))
        self.run_dir = self.tmp / "run1"
        self.mgr = runner.RunManager(self.tmp / "runs")
        self.mgr.state = {"run_id": None, "variants": 1, "size": [64, 64], "stage": "rendering"}

    def _write_bake_outputs(self, cat, iid, size=(64, 64)):
        out = self.run_dir / "output"
        raw = out / "raw" / cat / f"{iid}_v0.png"
        raw.parent.mkdir(parents=True, exist_ok=True)
        raw_gradient().save(raw)
        # bake_art-style transparent snap that must be replaced
        snapped = out / "snapped" / cat / f"{iid}_v0.png"
        snapped.parent.mkdir(parents=True, exist_ok=True)
        cut = comfy_backend.remove_background_flood(raw_gradient())
        comfy_backend.snap_to_grid(comfy_backend.crop_and_fit(cut, size), size).save(snapped)
        return raw, snapped

    def test_tile_snapped_overwritten_from_raw_opaque(self):
        raw, snapped = self._write_bake_outputs("item", "floor_a")
        entry = {"id": "floor_a", "category": "item",
                 "render_mode": "opaque_full_bleed_tile", "size": [64, 64]}
        self.mgr._retile_sdxl_outputs(self.run_dir, [entry])
        arr = np.asarray(Image.open(snapped))
        self.assertEqual(arr.shape, (64, 64, 4))
        self.assertTrue((arr[:, :, 3] == 255).all())
        expected = np.asarray(Image.open(raw).convert("RGB")
                              .resize((64, 64), Image.Resampling.NEAREST))
        self.assertTrue(np.array_equal(arr[:, :, :3], expected))
        cut = self.run_dir / "output" / "cutout" / "item" / "floor_a_v0.png"
        band = self.run_dir / "output" / "banded" / "item" / "floor_a_v0.png"
        self.assertTrue(cut.is_file() and band.is_file())
        self.assertTrue((np.asarray(Image.open(cut))[:, :, 3] == 255).all())
        tm = self.mgr._tile_meta["item/floor_a_v0"]
        self.assertEqual(tm["render_mode"], "opaque_full_bleed_tile")
        self.assertIsNone(tm["crop"])

    def test_backdrop_retile_records_crop(self):
        self._write_bake_outputs("item", "sky_v0")
        entry = {"id": "sky_v0", "category": "item",
                 "render_mode": "opaque_full_frame", "size": [256, 144]}
        self.mgr._retile_sdxl_outputs(self.run_dir, [entry])
        snapped = self.run_dir / "output" / "snapped" / "item" / "sky_v0_v0.png"
        img = Image.open(snapped)
        self.assertEqual(img.size, (256, 144))
        self.assertTrue((np.asarray(img)[:, :, 3] == 255).all())
        tm = self.mgr._tile_meta["item/sky_v0_v0"]
        self.assertEqual(tm["crop"]["box"], [0, 112, 512, 400])

    def test_non_tile_entries_untouched_and_missing_raw_is_a_warning(self):
        _, snapped = self._write_bake_outputs("item", "sword")
        before = snapped.read_bytes()
        entry = {"id": "sword", "category": "item"}  # no render_mode
        ghost = {"id": "ghost", "category": "item",
                 "render_mode": "opaque_full_bleed_tile"}  # no raw frame
        self.mgr._retile_sdxl_outputs(self.run_dir, [entry, ghost])
        self.assertEqual(snapped.read_bytes(), before, "cutout entry must be untouched")
        self.assertFalse((self.run_dir / "output" / "cutout" / "item" / "sword_v0.png").exists())
        self.assertEqual(self.mgr._tile_meta, {})
        joined = "\n".join(self.mgr._log)
        self.assertIn("raw frame missing", joined)


class TestQaRubricOpaque(unittest.TestCase):
    def test_default_rubric_unchanged(self):
        self.assertEqual(qa.rubric_text(False), qa.RUBRIC)
        self.assertIn("cutout cleanliness", qa.rubric_text(False))

    def test_opaque_rubric_does_not_penalise_missing_transparency(self):
        r = qa.rubric_text(True)
        self.assertNotIn("cutout cleanliness", r)
        self.assertIn("opaque", r)
        # every scored key survives so parse_scores still works
        for key in qa.SCORE_KEYS:
            self.assertIn(key, r)


TILE_ENTRIES = [
    {"id": "w22_tile_floor_a", "name": "Floor A", "category": "item",
     "slot": "terrain", "description": "worn bone floor plates",
     "flux_prompt": "flat top-down bone floor, edge-to-edge texture, fully opaque",
     "sdxl_prompt": "worn bone floor plates",
     "prompt_preoptimized": True, "render_mode": "opaque_full_bleed_tile",
     "asset_kind": "floor_tile", "batch_group": "terrain", "size": [64, 64]},
    {"id": "sky_backdrop", "name": "Sky", "category": "item",
     "slot": "background", "description": "dusk sky over the bone fields",
     "flux_prompt": "dusk sky gradient, fully opaque full frame",
     "sdxl_prompt": "dusk sky over the bone fields",
     "prompt_preoptimized": True, "render_mode": "opaque_full_frame",
     "asset_kind": "backdrop", "batch_group": "background", "size": [256, 144]},
    {"id": "iron_sword", "name": "Iron Sword", "category": "weapon",
     "description": "a plain iron sword",
     "prompt_preoptimized": False, "render_mode": "transparent_cutout",
     "asset_kind": "object", "batch_group": "object", "size": [64, 64]},
]


class TileRunBase(RunBase):
    """RunBase with a QA fake that accepts (and records) the opaque flag."""

    def patches(self, target_health=True, baker=None):
        ps = super().patches(target_health=target_health, baker=baker)
        calls = []

        def fake_qa(desc, uri, timeout=180.0, base_url=None, opaque=False):
            calls.append(opaque)
            return json.dumps({"accuracy": 8, "render_quality": 8,
                               "anchor_ease": 8, "style_cohesion": 8})

        ps.append(mock.patch.object(runner.qa, "ask_qwen_score", fake_qa))
        self.qa_opaque_calls = calls
        return ps


class TestTileFluxRun(TileRunBase):
    def test_flux_run_tile_backdrop_and_object(self):
        src = self.tmp / "tiles.json"
        src.write_text(json.dumps({"concepts": TILE_ENTRIES}), encoding="utf-8")

        def run(m):
            return m.start(str(src), variants=1, rewrite=False,
                           llm_target="monolith", generator="comfyui_flux2_klein")

        ps = self.patches()
        for p in ps:
            p.start()
        try:
            mgr = runner.RunManager(self.tmp / "runs")
            rid = run(mgr)
            mgr.thread.join(timeout=60)
            self.assertFalse(mgr.thread.is_alive(), "pipeline hung")
        finally:
            for p in ps:
                p.stop()
        rd = mgr.runs_dir / rid
        state = json.loads((rd / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["stage"], "done", state.get("error"))
        results = {r["id"]: r for r in
                   json.loads((rd / "results.json").read_text(encoding="utf-8"))}
        self.assertEqual(len(results), 3)

        # entries.json / manifest carry the tile metadata
        entries = {e["id"]: e for e in
                   json.loads((rd / "entries.json").read_text(encoding="utf-8"))}
        self.assertEqual(entries["w22_tile_floor_a"]["render_mode"],
                         "opaque_full_bleed_tile")
        manifest = json.loads((rd / "manifest.json").read_text(encoding="utf-8"))
        mitems = {i["id"]: i for i in manifest["items"]}
        self.assertEqual(mitems["w22_tile_floor_a"]["render_mode"],
                         "opaque_full_bleed_tile")
        self.assertEqual(mitems["w22_tile_floor_a"]["asset_kind"], "floor_tile")
        self.assertEqual(mitems["w22_tile_floor_a"]["batch_group"], "terrain")
        self.assertEqual(mitems["sky_backdrop"]["size"], [256, 144])

        # prompts: tile/backdrop never ask for transparency; object keeps it
        prompts = {p["5"]["inputs"]["text"] for p in self.comfy.prompts}
        joined = "\n".join(prompts)
        self.assertIn("pixel art, flat top-down bone floor", joined)
        sword_prompt = next(t for t in prompts if "iron sword" in t.lower())
        self.assertTrue(sword_prompt.startswith("pixel art sprite, "))
        self.assertTrue(sword_prompt.endswith(", game asset, transparent background"))

        # outputs: tile 64x64 opaque full-frame downscale, backdrop 256x144,
        # object keeps transparency
        out = rd / "output"
        tile = np.asarray(Image.open(out / "snapped" / "item" / "w22_tile_floor_a_v0.png"))
        self.assertEqual(tile.shape, (64, 64, 4))
        self.assertTrue((tile[:, :, 3] == 255).all())
        raw_tile = Image.open(out / "raw" / "item" / "w22_tile_floor_a_v0.png")
        expected = np.asarray(raw_tile.convert("RGB").resize((64, 64), Image.Resampling.NEAREST))
        self.assertTrue(np.array_equal(tile[:, :, :3], expected))
        back = Image.open(out / "snapped" / "item" / "sky_backdrop_v0.png")
        self.assertEqual(back.size, (256, 144))
        self.assertTrue((np.asarray(back)[:, :, 3] == 255).all())
        sword = np.asarray(Image.open(out / "snapped" / "weapon" / "iron_sword_v0.png"))
        alphas = set(sword[:, :, 3].ravel().tolist())
        self.assertIn(0, alphas)
        self.assertIn(255, alphas)

        # result metadata: render_mode carried, backdrop crop recorded
        self.assertEqual(results["w22_tile_floor_a"]["render_mode"],
                         "opaque_full_bleed_tile")
        self.assertEqual(results["sky_backdrop"]["render_mode"], "opaque_full_frame")
        self.assertEqual(results["sky_backdrop"]["crop"]["box"], [0, 112, 512, 400])
        self.assertEqual(results["iron_sword"]["render_mode"], "transparent_cutout")
        self.assertNotIn("crop", results["iron_sword"])

        # QA: tile/backdrop scored with the opaque rubric, object without
        self.assertEqual(sorted(self.qa_opaque_calls), [False, True, True])

        # index.json records the tile mode + crop
        index = json.loads((out / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["item/w22_tile_floor_a_v0"]["render_mode"],
                         "opaque_full_bleed_tile")
        self.assertEqual(index["item/sky_backdrop_v0"]["crop"]["box"],
                         [0, 112, 512, 400])


if __name__ == "__main__":
    unittest.main()