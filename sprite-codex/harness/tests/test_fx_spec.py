# -*- coding: utf-8 -*-
"""FX1: validation + round-trip tests for fx_spec.py.

Mirrors the game's FxSpecValidator rules (docs/fx_spec.md): same errors
and warnings, unknown fields survive load/save unchanged.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import fx_spec  # noqa: E402

MINIMAL = {
    "schema_version": 1,
    "id": "demo.basic_bolt",
    "name": "Basic bolt",
    "seed": False,
    "duration_budget_ms": 200,
    "time_scale": 1.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0, "duration_ms": 120,
         "mode": "bolt", "color": "#e8d9a0", "speed_px_per_s": 640},
        {"id": "hit", "kind": "impact", "start_ms": 120, "duration_ms": 80,
         "shape": "ring", "shape_color": "#e8d9a0", "shape_radius_px": 12},
    ],
}


def spec_with(layers, **top):
    s = copy.deepcopy(MINIMAL)
    s["layers"] = layers
    s.update(top)
    return s


class TestValidation(unittest.TestCase):
    def assertError(self, spec, fragment):
        res = fx_spec.validate_spec(spec)
        self.assertFalse(res["valid"], msg=f"expected error containing {fragment!r}")
        self.assertTrue(any(fragment in e for e in res["errors"]),
                        msg=f"errors were: {res['errors']}")

    def assertWarning(self, spec, fragment):
        res = fx_spec.validate_spec(spec)
        self.assertTrue(any(fragment in w for w in res["warnings"]),
                        msg=f"warnings were: {res['warnings']}")

    def test_minimal_valid(self):
        res = fx_spec.validate_spec(copy.deepcopy(MINIMAL))
        self.assertTrue(res["valid"], msg=str(res))
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["warnings"], [])

    def test_bad_schema_version(self):
        self.assertError(spec_with([], schema_version=2),
                         "schema_version must be 1, got 2")
        self.assertError(spec_with([], schema_version=None),
                         "schema_version must be 1")

    def test_duplicate_layer_ids(self):
        layer = {"id": "same", "kind": "shake", "amplitude_px": 3}
        self.assertError(spec_with([layer, dict(layer)]),
                         "duplicate layer id 'same'")

    def test_unknown_layer_kind(self):
        self.assertError(spec_with([{"id": "x", "kind": "explosion"}]),
                         "unknown layer kind 'explosion'")

    def test_negative_times(self):
        self.assertError(spec_with([{"id": "x", "kind": "shake",
                                     "start_ms": -5}]),
                         "start_ms must not be negative")
        self.assertError(spec_with([{"id": "x", "kind": "shake",
                                     "duration_ms": -1}]),
                         "duration_ms must not be negative")
        self.assertError(spec_with([], duration_budget_ms=-10),
                         "duration_budget_ms must not be negative")

    def test_projectile_mode_rules(self):
        base = {"id": "p", "kind": "projectile"}
        self.assertError(spec_with([dict(base)]),
                         "projectile layer needs a mode")
        self.assertError(spec_with([dict(base, mode="rocket")]),
                         "unknown projectile mode 'rocket'")
        self.assertError(
            spec_with([dict(base, mode="sprite")]),
            "projectile mode 'sprite' needs sprite_art or procedural params")
        # sprite mode is fine with art OR procedural params
        self.assertTrue(fx_spec.validate_spec(
            spec_with([dict(base, mode="sprite", sprite_art="fx.a.b")]))["valid"])
        self.assertTrue(fx_spec.validate_spec(
            spec_with([dict(base, mode="sprite", color="#ffffff")]))["valid"])
        self.assertError(spec_with([dict(base, mode="line", easing="bounce")]),
                         "unknown easing 'bounce'")

    def test_trail_mode_rules(self):
        base = {"id": "t", "kind": "trail"}
        self.assertError(spec_with([dict(base)]),
                         "trail layer needs a mode")
        self.assertError(spec_with([dict(base, mode="smoke")]),
                         "unknown trail mode 'smoke'")
        self.assertError(spec_with([dict(base, mode="sprite_stamps")]),
                         "trail mode 'sprite_stamps' needs stamp_interval_ms")
        ramp_bad = [{"id": "t", "kind": "trail", "mode": "particles",
                     "color_ramp": [{"color": "#fff", "position": 1.5}]}]
        self.assertError(spec_with(ramp_bad),
                         "color_ramp positions must be between 0 and 1")
        ramp_ok = [{"id": "t", "kind": "trail", "mode": "particles",
                    "color_ramp": [{"color": "#fff", "position": 0.5}]}]
        self.assertTrue(fx_spec.validate_spec(spec_with(ramp_ok))["valid"])

    def test_impact_needs_something(self):
        self.assertError(spec_with([{"id": "i", "kind": "impact"}]),
                         "impact layer needs flipbook_art, a procedural "
                         "shape or burst params")
        self.assertError(
            spec_with([{"id": "i", "kind": "impact", "shape": "cone"}]),
            "unknown impact shape 'cone'")
        self.assertTrue(fx_spec.validate_spec(spec_with(
            [{"id": "i", "kind": "impact", "burst_count": 6}]))["valid"])

    def test_spawn_rules(self):
        self.assertError(spec_with([{"id": "s", "kind": "spawn"}]),
                         "spawn layer needs an art id or a procedural shape")
        self.assertError(
            spec_with([{"id": "s", "kind": "spawn", "shape": "star",
                        "motion": "zoom"}]),
            "unknown spawn motion 'zoom'")
        self.assertTrue(fx_spec.validate_spec(spec_with(
            [{"id": "s", "kind": "spawn", "art": "fx.spark"}]))["valid"])

    def test_unknown_fields_warn_but_pass(self):
        s = spec_with([], future_field={"a": 1})
        s["layers"] = [{"id": "x", "kind": "shake", "amplitude_px": 2,
                        "layer_future": True}]
        res = fx_spec.validate_spec(s)
        self.assertTrue(res["valid"])
        self.assertWarning(s, "unknown top-level field 'future_field'")
        self.assertWarning(s, "unknown field 'layer_future'")

    def test_art_id_warnings(self):
        s = spec_with([{"id": "p", "kind": "projectile", "mode": "sprite",
                        "sprite_art": "fx.missing.one"}])
        res = fx_spec.validate_spec(s, known_art_ids={"fx.other"})
        self.assertTrue(res["valid"])
        self.assertTrue(any(
            "art id 'fx.missing.one' (field 'sprite_art') is missing from "
            "the manifest" in w for w in res["warnings"]),
            msg=str(res["warnings"]))
        s2 = spec_with([{"id": "r", "kind": "residue", "art": ""}])
        res2 = fx_spec.validate_spec(s2, known_art_ids=set())
        self.assertTrue(any("field 'art' is an empty art id" in w
                            for w in res2["warnings"]),
                        msg=str(res2["warnings"]))


class TestRoundTrip(unittest.TestCase):
    def test_unknown_fields_survive_load_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec.json"
            spec = copy.deepcopy(MINIMAL)
            spec["tuner_notes"] = "keep me"
            spec["layers"][0]["glow_px"] = 4
            fx_spec.save_spec(spec, path)
            loaded = fx_spec.load_spec(path)
            self.assertEqual(loaded, spec)
            res = fx_spec.validate_spec(loaded)
            self.assertTrue(res["valid"])
            self.assertIn("unknown top-level field 'tuner_notes'",
                          res["warnings"])

    def test_parse_type_errors(self):
        with self.assertRaises(fx_spec.FxSpecError):
            fx_spec.parse_spec("[1, 2, 3]")
        with self.assertRaises(fx_spec.FxSpecError):
            fx_spec.parse_spec("{not json")
        with self.assertRaises(fx_spec.FxSpecError):
            fx_spec.parse_spec(json.dumps(
                dict(MINIMAL, layers="nope")))
        with self.assertRaises(fx_spec.FxSpecError):
            fx_spec.parse_spec(json.dumps(
                dict(MINIMAL, layers=[{"id": "x", "kind": "trail",
                                       "mode": "particles",
                                       "color_ramp": "notanarray"}])))
        with self.assertRaises(fx_spec.FxSpecError):
            fx_spec.parse_spec(json.dumps(
                dict(MINIMAL, layers=[{"id": "x", "kind": "trail",
                                       "mode": "particles",
                                       "color_ramp": [{"position": 0.5}]}])))

    def test_empty_template_is_valid(self):
        spec = fx_spec.empty_template("demo.new_one")
        res = fx_spec.validate_spec(spec)
        self.assertTrue(res["valid"], msg=str(res))
        self.assertEqual(spec["layers"], [])
        self.assertEqual(spec["duration_budget_ms"], 200)


if __name__ == "__main__":
    unittest.main()