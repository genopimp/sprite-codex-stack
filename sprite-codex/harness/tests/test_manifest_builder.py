# -*- coding: utf-8 -*-
"""Tests for harness/manifest_builder.py: baker-compatible manifests."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import manifest_builder  # noqa: E402
from parser import VALID_CATEGORIES  # noqa: E402

SAMPLE_ENTRIES = [
    {"id": "iron_sword", "category": "weapon", "slot": "weapon",
     "sdxl_prompt": "crimson sword", "name": "Iron Sword"},
    {"id": "moss_golem", "category": "class", "slot": "class",
     "sdxl_prompt": "mossy creature", "name": "Moss Golem"},
    {"id": "weird_thing", "category": "not_a_real_category", "slot": "x",
     "sdxl_prompt": "something odd", "name": "Weird Thing"},
]


class TestManifestBuilder(unittest.TestCase):
    def test_structure(self):
        m = manifest_builder.build_manifest(SAMPLE_ENTRIES)
        self.assertEqual(m["bg_color"], "#808080")
        self.assertEqual(m["variants"], 2)
        self.assertIn("pixel art", m["style"].lower())
        self.assertEqual(len(m["items"]), 3)
        for item in m["items"]:
            self.assertIn(item["category"], VALID_CATEGORIES)
            self.assertEqual(item["size"], [64, 64])
            self.assertTrue(item["desc"])
            self.assertTrue(item["id"])
            self.assertIn("slot", item)

    def test_invalid_category_maps_to_item(self):
        m = manifest_builder.build_manifest(SAMPLE_ENTRIES)
        weird = next(i for i in m["items"] if i["id"] == "weird_thing")
        self.assertEqual(weird["category"], "item")

    def test_custom_size_and_variants(self):
        m = manifest_builder.build_manifest(SAMPLE_ENTRIES[:1],
                                            size=(96, 96), variants=4)
        self.assertEqual(m["variants"], 4)
        self.assertEqual(m["items"][0]["size"], [96, 96])

    def test_empty_entries_raises(self):
        with self.assertRaises(ValueError):
            manifest_builder.build_manifest([])

    def test_write_manifest_roundtrip(self):
        m = manifest_builder.build_manifest(SAMPLE_ENTRIES)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "manifest.json"
            manifest_builder.write_manifest(m, p)
            loaded = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(loaded["items"], m["items"])
            self.assertEqual(loaded["bg_color"], "#808080")


if __name__ == "__main__":
    unittest.main()