# -*- coding: utf-8 -*-
"""FX2: full layer editor tests - every structural edit through the API.

Calls fx_api.handle directly with a temp fake game repo: no generation,
no network, no Godot process, no HTTP server needed.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import fx_api  # noqa: E402
import fx_spec  # noqa: E402
import fx_store  # noqa: E402

SPEC = {
    "schema_version": 1,
    "id": "power.align_strike",
    "name": "Align Strike",
    "seed": True,
    "duration_budget_ms": 200,
    "time_scale": 1.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0,
         "duration_ms": 120, "z": 0, "enabled": True, "mode": "bolt",
         "color": "#e8d9a0", "speed_px_per_s": 640},
        {"id": "hit", "kind": "impact", "start_ms": 120, "duration_ms": 80,
         "z": 0, "enabled": True, "shape": "ring",
         "shape_color": "#e8d9a0", "shape_radius_px": 12},
    ],
}


class FxEditTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxedit_test_"))
        self.game = self.tmp / "game"
        fx_dir = self.game / "data" / "themes" / "cancellith" / "fx"
        fx_dir.mkdir(parents=True)
        (fx_dir / "power.align_strike.json").write_text(
            json.dumps(SPEC), encoding="utf-8")
        settings = self.tmp / "fx_settings.json"
        settings.write_text(json.dumps(
            {"game_repo": str(self.game), "theme": "cancellith"}),
            encoding="utf-8")
        self.store = fx_store.FxStore(settings_path=settings,
                                      work_root=self.tmp / "fx_work")
        self.working = self.store.working_path("power.align_strike")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, action, **body):
        body.setdefault("id", "power.align_strike")
        status, data = fx_api.handle(self.store, "POST",
                                     "/api/fx/" + action, body=body)
        return status, data

    def disk_spec(self):
        return json.loads(self.working.read_text(encoding="utf-8"))

    def open_first(self):
        status, data = self.call("open")
        self.assertEqual(status, 200)
        return data
class TestStructuralEdits(FxEditTestBase):
    def test_add_every_kind(self):
        self.open_first()
        kinds = list(fx_spec.LAYER_KINDS)
        for kind in kinds:
            status, data = self.call("layer_add", kind=kind)
            self.assertEqual(status, 200, data)
            self.assertTrue(data["saved"], data)
        layers = data["spec"]["layers"]
        self.assertEqual(len(layers), 2 + len(kinds))
        ids = [l["id"] for l in layers]
        self.assertEqual(len(ids), len(set(ids)))
        added = layers[2:]
        self.assertEqual([l["kind"] for l in added], kinds)
        for layer in added:
            self.assertTrue(layer["enabled"])
        # the add was saved to working.json atomically
        self.assertEqual(self.disk_spec()["layers"], layers)

    def test_add_invalid_kind_rejected(self):
        self.open_first()
        status, data = self.call("layer_add", kind="explosion")
        self.assertEqual(status, 400)
        self.assertIn("error", data)
        self.assertEqual(len(self.disk_spec()["layers"]), 2)

    def test_remove_layer(self):
        self.open_first()
        status, data = self.call("layer_remove", layer_id="hit")
        self.assertEqual(status, 200)
        self.assertEqual([l["id"] for l in data["spec"]["layers"]], ["bolt"])
        self.assertEqual([l["id"] for l in self.disk_spec()["layers"]],
                         ["bolt"])
        status, data = self.call("layer_remove", layer_id="nope")
        self.assertEqual(status, 400)

    def test_duplicate_layer(self):
        self.open_first()
        status, data = self.call("layer_duplicate", layer_id="bolt")
        self.assertEqual(status, 200)
        layers = data["spec"]["layers"]
        self.assertEqual([l["id"] for l in layers],
                         ["bolt", "bolt_copy", "hit"])
        clone = dict(layers[1])
        orig = dict(layers[0])
        self.assertEqual(clone.pop("id"), "bolt_copy")
        orig.pop("id")
        self.assertEqual(clone, orig)  # identical apart from the id
        self.assertEqual([l["id"] for l in self.disk_spec()["layers"]],
                         ["bolt", "bolt_copy", "hit"])

    def test_move_layers(self):
        self.open_first()
        status, data = self.call("layer_move", layer_id="hit",
                                 direction="up")
        self.assertEqual(status, 200)
        self.assertEqual([l["id"] for l in data["spec"]["layers"]],
                         ["hit", "bolt"])
        status, data = self.call("layer_move", layer_id="hit",
                                 direction="up")
        self.assertEqual(status, 400)  # already at the top
        status, data = self.call("layer_move", layer_id="hit", index=1)
        self.assertEqual(status, 200)
        self.assertEqual([l["id"] for l in data["spec"]["layers"]],
                         ["bolt", "hit"])
        self.assertEqual([l["id"] for l in self.disk_spec()["layers"]],
                         ["bolt", "hit"])

    def test_enable_disable(self):
        self.open_first()
        status, data = self.call("layer_enabled", layer_id="bolt",
                                 enabled=False)
        self.assertEqual(status, 200)
        bolt = data["spec"]["layers"][0]
        self.assertFalse(bolt["enabled"])
        self.assertFalse(self.disk_spec()["layers"][0]["enabled"])
        status, data = self.call("layer_enabled", layer_id="bolt",
                                 enabled="yes")
        self.assertEqual(status, 400)
class TestFieldEdits(FxEditTestBase):
    def test_set_and_reject_field(self):
        self.open_first()
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="color", value="#ff0000")
        self.assertEqual(status, 200)
        self.assertEqual(self.disk_spec()["layers"][0]["color"], "#ff0000")
        # semantic error: rejected, nothing written
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="mode", value="warp")
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertFalse(data["saved"])
        self.assertEqual(data["field"], "mode")
        self.assertTrue(data["errors"])
        self.assertEqual(self.disk_spec()["layers"][0]["mode"], "bolt")
        # wrong type: rejected
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="start_ms", value="soon")
        self.assertEqual(status, 400)
        # negative duration: rejected by the validator
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="duration_ms", value=-5)
        self.assertFalse(data["ok"])
        self.assertEqual(self.disk_spec()["layers"][0]["duration_ms"], 120)

    def test_protected_and_unknown_fields(self):
        self.open_first()
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="kind", value="trail")
        self.assertEqual(status, 400)
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="custom_extra", value=3)
        self.assertEqual(status, 200)  # unknown fields survive as warnings
        self.assertTrue(data["warnings"])
        self.assertEqual(self.disk_spec()["layers"][0]["custom_extra"], 3)

    def test_top_level_fields(self):
        self.open_first()
        for field, value in (("name", "Renamed"),
                             ("duration_budget_ms", 350),
                             ("time_scale", 1.25)):
            status, data = self.call("top_field", field=field, value=value)
            self.assertEqual(status, 200, data)
            self.assertTrue(data["saved"], data)
        disk = self.disk_spec()
        self.assertEqual(disk["name"], "Renamed")
        self.assertEqual(disk["duration_budget_ms"], 350)
        self.assertEqual(disk["time_scale"], 1.25)
        status, data = self.call("top_field", field="duration_budget_ms",
                                 value=-1)
        self.assertFalse(data["ok"])
        self.assertEqual(data["field"], "duration_budget_ms")
        self.assertEqual(self.disk_spec()["duration_budget_ms"], 350)
        status, data = self.call("top_field", field="name", value=7)
        self.assertEqual(status, 400)
        status, data = self.call("top_field", field="id", value="other")
        self.assertEqual(status, 400)
    def test_mode_switch_keeps_other_mode_params(self):
        self.open_first()
        # projectile: sprite mode with art + procedural params
        for field, value in (("mode", "sprite"),
                             ("sprite_art", "fx.align.sprite"),
                             ("width_px", 6), ("easing", "ease_out")):
            status, data = self.call("layer_field", layer_id="bolt",
                                     field=field, value=value)
            self.assertEqual(status, 200, data)
            self.assertTrue(data["saved"], data)
        # switch to procedural line mode: sprite params stay on the layer
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="mode", value="line")
        self.assertTrue(data["saved"], data)
        bolt = data["spec"]["layers"][0]
        self.assertEqual(bolt["mode"], "line")
        self.assertEqual(bolt["sprite_art"], "fx.align.sprite")
        self.assertEqual(bolt["width_px"], 6)
        # switch back: everything is restored and valid
        status, data = self.call("layer_field", layer_id="bolt",
                                 field="mode", value="sprite")
        self.assertTrue(data["saved"], data)
        self.assertTrue(data["spec"]["layers"][0]["sprite_art"])
        self.assertEqual(self.disk_spec()["layers"][0]["sprite_art"],
                         "fx.align.sprite")

    def test_impact_flipbook_to_procedural_and_back(self):
        self.open_first()
        status, data = self.call("layer_field", layer_id="hit",
                                 field="flipbook_art",
                                 value="fx.align.burst")
        self.assertTrue(data["saved"], data)
        # procedural shape alongside the flipbook art
        status, data = self.call("layer_field", layer_id="hit",
                                 field="shape", value="shards")
        self.assertTrue(data["saved"], data)
        # back to pure flipbook: dropping shape keeps the art
        status, data = self.call("layer_field", layer_id="hit",
                                 field="shape", value=None)
        self.assertTrue(data["saved"], data)
        hit = data["spec"]["layers"][1]
        self.assertNotIn("shape", hit)
        self.assertEqual(hit["flipbook_art"], "fx.align.burst")
        self.assertTrue(data["ok"])
        self.assertEqual(self.disk_spec()["layers"][1]["flipbook_art"],
                         "fx.align.burst")

    def test_edit_auto_opens_shipped_without_touching_it(self):
        # never opened: the edit opens the working copy on demand
        status, data = self.call("layer_add", kind="flash")
        self.assertEqual(status, 200, data)
        self.assertTrue(self.working.is_file())
        shipped = self.store.shipped_path("power.align_strike")
        self.assertEqual(json.loads(shipped.read_text(encoding="utf-8")),
                         SPEC)  # shipped file untouched
        self.assertEqual(len(self.disk_spec()["layers"]), 3)

    def test_unknown_effect_and_layer(self):
        status, data = self.call("layer_add", kind="flash")
        # the effect exists (shipped), so this succeeds; now a bad layer id
        self.assertEqual(status, 200, data)
        status, data = self.call("layer_remove", layer_id="ghost")
        self.assertEqual(status, 400)
        status, data = fx_api.handle(
            self.store, "POST", "/api/fx/layer_add",
            body={"id": "power.nope", "kind": "flash"})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()