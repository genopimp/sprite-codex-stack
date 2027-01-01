# -*- coding: utf-8 -*-
"""FX8: the effect-still art batch JSON must load through the intake parser
and cover every art id the 12 shipped fx seed specs reference."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import parser as desc_parser  # noqa: E402

BATCH = HARNESS / "batches" / "sprite_batch_fx_effects.json"

# Art ids referenced by the shipped seed specs in the game repo
# (data/themes/cancellith/fx/seeds/*.json), read 2027-01-01. demo.basic_bolt
# is fully procedural and needs no still.
SEED_ART_IDS = {
    "fx.demo.rot_drip", "fx.demo.rot_pile",
    "fx.demo.gloom_shell",
    "fx.demo.maggot",
    "fx.align_strike.decal", "fx.align_strike.flakes", "fx.align_strike.shaving",
    "fx.breath_draw.stick",
    "fx.breath_pledge.lumen",
    "fx.debt_invoice.lace", "fx.debt_invoice.ledger_ring", "fx.debt_invoice.ring",
    "fx.lease_lock.rent_token", "fx.lease_lock.ring_stamp", "fx.lease_lock.seat",
    "fx.plate_leash.glaze", "fx.plate_leash.gloss",
    "fx.seep_gift.drop", "fx.seep_gift.puddle",
    "fx.w22_cupflinger.disc", "fx.w22_cupflinger.rim_stamp",
}


class TestFxBatchFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = json.loads(BATCH.read_text(encoding="utf-8"))
        cls.concepts = cls.raw["concepts"]
        cls.entries = desc_parser.load_and_normalize(BATCH)

    def test_loads_through_intake_parser(self):
        self.assertEqual(len(self.entries), len(self.concepts))
        self.assertEqual(len(self.concepts), 21)

    def test_world_block_copied_from_terrain_batch(self):
        world = self.raw["world"]
        self.assertEqual(world.get("world_id"), "22_cancellith")
        self.assertEqual(world.get("name"), "Cancellith")
        self.assertIn("premise", world)

    def test_ids_are_the_seed_spec_art_ids(self):
        ids = {c["id"] for c in self.concepts}
        self.assertEqual(ids, SEED_ART_IDS)

    def test_every_entry_has_required_fields(self):
        for c in self.concepts:
            for key in ("id", "name", "category", "description", "colors",
                        "materials", "silhouette_pose", "features_parts",
                        "props_motifs", "world_id", "world_name",
                        "flux_prompt", "prompt_preoptimized", "batch_group",
                        "asset_kind", "game_ref", "render_mode", "size"):
                self.assertIn(key, c, f"{c.get('id')} missing {key}")
            self.assertEqual(c["category"], "effect")
            self.assertTrue(c["prompt_preoptimized"])
            self.assertEqual(c["render_mode"], "transparent_cutout")
            self.assertEqual(c["batch_group"], "fx_effects")
            self.assertEqual(c["size"], [64, 64])
            self.assertEqual(c["world_id"], "22_cancellith")

    def test_prompts_describe_centered_still_pixel_art(self):
        for c in self.concepts:
            p = c["flux_prompt"]
            self.assertIn("single centered", p)
            self.assertIn("flat clean solid background", p)
            self.assertIn("pixel art", p)
            self.assertNotIn("\n", p)

    def test_normalized_categories_and_unique_ids(self):
        ids = [e["id"] for e in self.entries]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(e["category"] == "effect" for e in self.entries))


if __name__ == "__main__":
    unittest.main()