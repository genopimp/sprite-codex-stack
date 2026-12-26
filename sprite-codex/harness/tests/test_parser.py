# -*- coding: utf-8 -*-
"""Tests for harness/parser.py: format auto-detection, normalization, ids."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
REPO = HARNESS.parent
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import parser as desc_parser  # noqa: E402


class TestParseFormats(unittest.TestCase):
    def test_json_array(self):
        text = ('[{"id": "a", "name": "A", "category": "weapon", '
                '"sdxl_prompt": "crimson sword"},'
                ' {"name": "B", "description": "mossy shield"}]')
        entries = desc_parser.parse_text(text)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["id"], "a")

    def test_wrapped_json_object(self):
        text = '{"archetypes": [{"name": "Moth Saint", "lore": "a winged pilgrim"}]}'
        entries = desc_parser.parse_text(text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["name"], "Moth Saint")

    def test_jsonl(self):
        text = '{"name": "One", "description": "first"}\n{"name": "Two"}\n# comment\n'
        entries = desc_parser.parse_text(text)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[1]["name"], "Two")

    def test_markdown(self):
        text = ("# Sprites\n"
                "- **Iron Golem** - a hulking rusted construct\n"
                "- Ash Wraith: a smoky hooded spirit\n"
                "1. Crystal Bud - a glowing sprout\n")
        entries = desc_parser.parse_text(text)
        self.assertGreaterEqual(len(entries), 2)
        names = " ".join(e.get("name", "") for e in entries)
        self.assertIn("Iron Golem", names)

    def test_plain_text(self):
        text = "A rusty iron mask\nA glowing mushroom priest\n"
        entries = desc_parser.parse_text(text)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["description"], "A rusty iron mask")

    def test_empty(self):
        self.assertEqual(desc_parser.parse_text("   "), [])


class TestIdsAndCategories(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(desc_parser.slugify("Moss  Golem!!"), "moss_golem")
        self.assertEqual(desc_parser.slugify("!!!"), "sprite")

    def test_dedupe(self):
        seen = set()
        self.assertEqual(desc_parser.dedupe_id("golem", seen), "golem")
        self.assertEqual(desc_parser.dedupe_id("golem", seen), "golem_2")
        self.assertEqual(desc_parser.dedupe_id("golem", seen), "golem_3")

    def test_map_category_valid(self):
        self.assertEqual(desc_parser.map_category("weapon"), "weapon")
        self.assertEqual(desc_parser.map_category("Cloak"), "cloak")

    def test_map_category_hints(self):
        self.assertEqual(desc_parser.map_category("moss golem",
                                                  text="a creature of moss"), "class")
        self.assertEqual(desc_parser.map_category(None,
                                                  text="a curved iron sword"), "weapon")

    def test_map_category_default(self):
        self.assertEqual(desc_parser.map_category("gibberish", text=""), "item")
        self.assertEqual(desc_parser.map_category(None, text=""), "item")

    def test_normalize_dedupes_ids(self):
        raw = [{"name": "Golem"}, {"name": "Golem"}, {"name": "Golem!"}]
        out = desc_parser.normalize_all(raw)
        ids = [e["id"] for e in out]
        self.assertEqual(ids, ["golem", "golem_2", "golem_3"])
        for e in out:
            self.assertIn(e["category"], desc_parser.VALID_CATEGORIES)
            self.assertTrue(e["sdxl_prompt"])


class TestRepoSources(unittest.TestCase):
    """Dry check: both repo source files must normalize fully."""

    def test_archetypes_json(self):
        path = REPO / "archetypes.json"
        if not path.exists():
            self.skipTest("archetypes.json not present")
        entries = desc_parser.load_and_normalize(path)
        self.assertTrue(entries)
        for e in entries:
            self.assertTrue(e["id"], e)
            self.assertTrue(e["name"], e)
            self.assertIn(e["category"], desc_parser.VALID_CATEGORIES, e)
            self.assertTrue(e["sdxl_prompt"].strip(), e)

    def test_tiers_test_json(self):
        path = REPO / "tiers_test.json"
        if not path.exists():
            self.skipTest("tiers_test.json not present")
        entries = desc_parser.load_and_normalize(path)
        self.assertEqual(len(entries), 16)
        for e in entries:
            self.assertTrue(e["id"], e)
            self.assertIn(e["category"], desc_parser.VALID_CATEGORIES, e)
            self.assertTrue(e["sdxl_prompt"].strip(), e)


if __name__ == "__main__":
    unittest.main()