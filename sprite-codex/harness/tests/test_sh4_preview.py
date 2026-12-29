"""SH4: 3x3 seam preview in the UI.

The seam preview itself is front-end only, so these tests verify the
contract statically: static/index.html tiles tile/backdrop results in a
3x3 nearest-neighbour grid behind a toggle, and normal sprite cards keep
the untouched single-image markup. The pool store must carry render_mode
onto instances so Pool-view tile cards get the toggle as well.
"""
import json
import re
import tempfile
import unittest
from pathlib import Path

import lineage

HARNESS_DIR = Path(__file__).resolve().parents[1]
INDEX_HTML = HARNESS_DIR / "static" / "index.html"


class TestSeamPreviewUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX_HTML.read_text(encoding="utf-8")

    def test_seam_preview_markup_present(self):
        for marker in ("tiletoggle", "tilewrap", "tile3x3"):
            self.assertIn(marker, self.html,
                          "index.html is missing SH4 seam-preview " + marker)

    def test_tiled_view_repeats_image_without_smoothing(self):
        # 3x3 grid via CSS background repeat at one third of the box,
        # rendered nearest-neighbour (pixelated / crisp-edges).
        self.assertIn("background-repeat: repeat;", self.html)
        self.assertIn("background-size: 33.3334% 33.3334%;", self.html)
        self.assertIn("image-rendering: pixelated", self.html)
        self.assertIn("image-rendering: crisp-edges", self.html)

    def test_toggle_is_gated_on_tile_render_modes_only(self):
        m = re.search(r"function isTileRec\(rec, inst\) \{(.*?)\n\}",
                      self.html, re.S)
        self.assertIsNotNone(m, "isTileRec() helper not found in index.html")
        body = m.group(1)
        self.assertIn("opaque_full_bleed_tile", body)
        self.assertIn("opaque_full_frame", body)
        # cutout sprites (and entries without render_mode) never qualify
        self.assertNotIn("transparent_cutout", body)

    def test_tiled_elements_only_in_tile_branch(self):
        # The tilewrap div and toggle button are emitted only inside the
        # `(tile ? ...` conditional, so object/sprite cards render exactly
        # as before SH4.
        self.assertIn("""'<div class="previewbox' + (tile ? " tilemode\"""",
                      self.html)
        self.assertIn("""(tile ? '<div class="tilewrap\"""", self.html)
        self.assertIn("""'<button type="button" class="tiletoggle keyBtn'""",
                      self.html)
        # plain single-image preview markup is still the default path
        self.assertIn("""'<img class="preview" loading="lazy" src="'""",
                      self.html)

    def test_toggle_handler_switches_tile3x3_state(self):
        m = re.search(r'closest\("button\.tiletoggle"\)(.*?)return;',
                      self.html, re.S)
        self.assertIsNotNone(m, "tiletoggle click handler not found")
        body = m.group(1)
        self.assertIn("state.tile3x3", body)
        self.assertIn('classList.toggle("tile3x3"', body)


class TestPoolCarriesRenderMode(unittest.TestCase):
    """Pool instances keep render_mode so tile cards get the 3x3 toggle
    in the Pool view too; object entries stay render_mode=None."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sh4_"))
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        self.store = lineage.LineageStore(self.runs)

    def _instance(self, rec, entry=None):
        self.store.record_result(str(rec["run_id"]), rec, entry or {})
        pool = self.store.get_pool(backfill=False)
        for inst in pool["instances"]:
            if inst["instance_id"] == rec.get("instance_id") or \
                    inst["entry_id"] == rec["id"]:
                return inst
        self.fail("instance not found in pool")

    def test_tile_instance_carries_render_mode(self):
        rec = {"run_id": "r1", "id": "moss_tile", "category": "terrain",
               "variant": 0, "image": "media/r1/x.png",
               "render_mode": "opaque_full_bleed_tile"}
        inst = self._instance(rec)
        self.assertEqual(inst["render_mode"], "opaque_full_bleed_tile")

    def test_backdrop_instance_carries_render_mode(self):
        rec = {"run_id": "r2", "id": "cave_bg", "category": "background",
               "variant": 0, "image": "media/r2/y.png",
               "render_mode": "opaque_full_frame"}
        inst = self._instance(rec)
        self.assertEqual(inst["render_mode"], "opaque_full_frame")

    def test_object_instance_render_mode_is_none(self):
        rec = {"run_id": "r3", "id": "barrel", "category": "object",
               "variant": 0, "image": "media/r3/z.png",
               "render_mode": "transparent_cutout"}
        inst = self._instance(rec)
        # cutout entries keep the plain single-image card: no tile mode.
        self.assertNotIn(inst.get("render_mode"),
                         ("opaque_full_bleed_tile", "opaque_full_frame"))

    def test_render_mode_falls_back_to_entry_meta(self):
        rec = {"run_id": "r4", "id": "tile_fallback", "category": "terrain",
               "variant": 0, "image": "media/r4/w.png"}
        inst = self._instance(rec, {"id": "tile_fallback",
                                    "render_mode": "opaque_full_bleed_tile"})
        self.assertEqual(inst["render_mode"], "opaque_full_bleed_tile")

    def test_plain_entry_has_null_render_mode(self):
        rec = {"run_id": "r5", "id": "old_sprite", "category": "item",
               "variant": 0, "image": "media/r5/v.png"}
        inst = self._instance(rec, {"id": "old_sprite"})
        self.assertIsNone(inst.get("render_mode"))


if __name__ == "__main__":
    unittest.main()