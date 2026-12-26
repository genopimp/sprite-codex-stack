# -*- coding: utf-8 -*-
"""Tests for harness/clip_trim.py: token counting + prompt trimming."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import clip_trim  # noqa: E402


class TestClipTrim(unittest.TestCase):
    def test_empty_stays_empty(self):
        self.assertEqual(clip_trim.trim_prompt(""), "")
        self.assertEqual(clip_trim.count_tokens(""), 0)

    def test_short_prompt_unchanged(self):
        text = "a small crimson sword with a gold hilt"
        self.assertEqual(clip_trim.trim_prompt(text, use_transformers=False), text)

    def test_long_prompt_within_limit(self):
        # way over the 75-token CLIP budget
        text = ", ".join(f"phrase number {i} with extra descriptive words"
                         for i in range(40))
        trimmed = clip_trim.trim_prompt(text, use_transformers=False)
        self.assertLessEqual(clip_trim.count_tokens(trimmed, use_transformers=False),
                             clip_trim.MAX_SUBJECT_TOKENS)
        self.assertTrue(trimmed)  # never empty

    def test_single_huge_word_cropped(self):
        text = "word " * 500
        trimmed = clip_trim.trim_prompt(text, use_transformers=False)
        self.assertLessEqual(clip_trim.count_tokens(trimmed, use_transformers=False),
                             clip_trim.MAX_SUBJECT_TOKENS)
        self.assertTrue(trimmed)

    def test_strip_style_boilerplate(self):
        out = clip_trim.strip_style_boilerplate(
            "pixel art sprite of a knight, 16-bit, transparent background, "
            "high quality, three kings, best quality")
        low = out.lower()
        for banned in ("pixel art", "16-bit", "sprite", "transparent background",
                       "high quality", "three ", "best quality"):
            self.assertNotIn(banned, low)


if __name__ == "__main__":
    unittest.main()