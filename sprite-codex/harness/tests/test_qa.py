# -*- coding: utf-8 -*-
"""Tests for harness/qa.py: robust score JSON parsing, clamping, overall."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import qa  # noqa: E402
import prompts  # noqa: E402


class TestParseScores(unittest.TestCase):
    def test_plain_json(self):
        text = ('{"accuracy": 7, "render_quality": 8, "anchor_ease": 6, '
                '"style_cohesion": 9, "notes": "Clean silhouette.", '
                '"pass_flag": true}')
        s = qa.parse_scores(text)
        self.assertEqual(s["accuracy"], 7)
        self.assertEqual(s["render_quality"], 8)
        self.assertEqual(s["anchor_ease"], 6)
        self.assertEqual(s["style_cohesion"], 9)
        self.assertEqual(s["notes"], "Clean silhouette.")
        self.assertTrue(s["pass_flag"])

    def test_fenced_json_with_prose(self):
        text = ('Sure! Here is the review:\n```json\n{"accuracy": 5, '
                '"render_quality": 5, "anchor_ease": 5, "style_cohesion": 5, '
                '"notes": "Meh", "pass_flag": false}\n```\nHope that helps.')
        s = qa.parse_scores(text)
        self.assertEqual(s["accuracy"], 5)
        self.assertFalse(s["pass_flag"])

    def test_malformed_raises(self):
        for bad in ("", "no json here", "{unbalanced", "```", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                qa.parse_scores(bad)

    def test_clamping(self):
        text = ('{"accuracy": 42, "render_quality": -3, "anchor_ease": "8", '
                '"style_cohesion": "maybe", "notes": "", "pass_flag": "yes"}')
        s = qa.parse_scores(text)
        self.assertEqual(s["accuracy"], 10)   # clamped high
        self.assertEqual(s["render_quality"], 1)  # clamped low
        self.assertEqual(s["anchor_ease"], 8)     # numeric string parsed
        self.assertEqual(s["style_cohesion"], 5)  # garbage -> default
        # non-bool pass_flag falls back to overall >= threshold
        self.assertEqual(s["pass_flag"], s["overall"] >= qa.PASS_THRESHOLD)

    def test_overall_weighted(self):
        text = ('{"accuracy": 10, "render_quality": 10, "anchor_ease": 10, '
                '"style_cohesion": 10, "notes": "perfect", "pass_flag": true}')
        s = qa.parse_scores(text)
        expected = round(sum(10 * qa.WEIGHTS[k] for k in qa.SCORE_KEYS), 1)
        self.assertEqual(s["overall"], expected)
        self.assertEqual(s["overall"], 10.0)

    def test_missing_keys_default(self):
        s = qa.parse_scores('{"notes": "sparse"}')
        for k in qa.SCORE_KEYS:
            self.assertEqual(s[k], 5)  # default when missing
        self.assertEqual(s["notes"], "sparse")


class _Capture:
    """Monkeypatch http_json_post and record the payload that was sent."""

    def __init__(self, module, content):
        self.module = module
        self.content = content
        self.calls = []

    def __enter__(self):
        self.orig = self.module.http_json_post

        def fake(url, payload, timeout=120.0):
            self.calls.append({"url": url, "payload": payload, "timeout": timeout})
            return {"choices": [{"message": {"content": self.content}}]}

        self.module.http_json_post = fake
        return self

    def __exit__(self, *exc):
        self.module.http_json_post = self.orig
        return False


class TestThinkingDisabledPayloads(unittest.TestCase):
    def test_ask_qwen_score_disables_thinking_and_enforces_json(self):
        answer = ('{"accuracy": 7, "render_quality": 8, "anchor_ease": 6, '
                  '"style_cohesion": 7, "notes": "ok", "pass_flag": true}')
        with _Capture(qa, answer) as cap:
            out = qa.ask_qwen_score("a fungal priest", "data:image/png;base64,AAAA",
                                    base_url="http://192.168.53.51:8080/")
        self.assertEqual(out, answer)
        self.assertEqual(len(cap.calls), 1)
        self.assertEqual(cap.calls[0]["url"],
                         "http://192.168.53.51:8080/v1/chat/completions")
        p = cap.calls[0]["payload"]
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(p["response_format"], {"type": "json_object"})
        self.assertGreaterEqual(p["max_tokens"], 1024)
        self.assertIs(p["stream"], False)

    def test_rewrite_prompt_disables_thinking(self):
        with _Capture(prompts, '"A hunched fungal priest, lavender spore crown"') as cap:
            out = prompts.rewrite_prompt(
                "A hunched fungal priest with a drifting lavender spore cloud crown",
                base_url="http://192.168.53.51:8080")
        self.assertEqual(out, "A hunched fungal priest, lavender spore crown")
        self.assertEqual(len(cap.calls), 1)
        self.assertEqual(cap.calls[0]["url"],
                         "http://192.168.53.51:8080/v1/chat/completions")
        p = cap.calls[0]["payload"]
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        self.assertGreaterEqual(p["max_tokens"], 512)
        self.assertIs(p["stream"], False)


if __name__ == "__main__":
    unittest.main()