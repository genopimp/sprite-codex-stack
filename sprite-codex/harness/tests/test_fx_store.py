# -*- coding: utf-8 -*-
"""FX1: fx_store.py tests on a temp folder as the fake game repo."""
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
import fx_store  # noqa: E402

SPEC_A = {
    "schema_version": 1,
    "id": "power.align_strike",
    "name": "Align Strike",
    "seed": True,
    "duration_budget_ms": 200,
    "time_scale": 1.0,
    "layers": [
        {"id": "bolt", "kind": "projectile", "start_ms": 0, "duration_ms": 120,
         "mode": "bolt", "color": "#e8d9a0", "speed_px_per_s": 640},
        {"id": "hit", "kind": "impact", "start_ms": 120, "duration_ms": 80,
         "shape": "ring", "shape_color": "#e8d9a0", "shape_radius_px": 12},
    ],
}
SPEC_B = copy.deepcopy(SPEC_A)
SPEC_B.update({"id": "power.second_hit", "name": "Second Hit", "seed": True})


class StoreTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxstore_test_"))
        self.game = self.tmp / "game"
        self.fx_dir = self.game / "data" / "themes" / "cancellith" / "fx"
        self.fx_dir.mkdir(parents=True)
        (self.fx_dir / "power.align_strike.json").write_text(
            json.dumps(SPEC_A), encoding="utf-8")
        (self.fx_dir / "power.second_hit.json").write_text(
            json.dumps(SPEC_B), encoding="utf-8")
        (self.fx_dir / "manifest.json").write_text(
            json.dumps({"fx.align_strike.projectile": "art/x.png"}),
            encoding="utf-8")
        (self.fx_dir / "bindings.json").write_text("{}", encoding="utf-8")
        self.work = self.tmp / "fx_work"
        settings = self.tmp / "fx_settings.json"
        settings.write_text(json.dumps(
            {"game_repo": str(self.game), "theme": "cancellith"}),
            encoding="utf-8")
        self.store = fx_store.FxStore(settings_path=settings,
                                      work_root=self.work)


class TestList(StoreTestBase):
    def test_list_shipped_effects_only(self):
        data = self.store.list_effects()
        ids = [e["id"] for e in data["effects"]]
        self.assertEqual(ids, ["power.align_strike", "power.second_hit"])
        self.assertNotIn("manifest", ids)
        self.assertNotIn("bindings", ids)
        first = data["effects"][0]
        self.assertTrue(first["shipped"])
        self.assertFalse(first["has_working"])
        self.assertEqual(first["name"], "Align Strike")
        self.assertTrue(first["seed"])

    def test_list_includes_working_copies(self):
        self.store.create_effect("demo.brand_new", name="Brand New")
        data = self.store.list_effects()
        ids = [e["id"] for e in data["effects"]]
        self.assertIn("demo.brand_new", ids)
        entry = next(e for e in data["effects"] if e["id"] == "demo.brand_new")
        self.assertFalse(entry["shipped"])
        self.assertTrue(entry["has_working"])
        # an effect with both shipped and working is one entry
        self.store.open_effect("power.align_strike")
        data = self.store.list_effects()
        hits = [e for e in data["effects"] if e["id"] == "power.align_strike"]
        self.assertEqual(len(hits), 1)
        self.assertTrue(hits[0]["shipped"])
        self.assertTrue(hits[0]["has_working"])

    def test_list_missing_fx_dir_is_empty(self):
        (self.tmp / "s2.json").write_text(json.dumps(
            {"game_repo": str(self.tmp / "empty"), "theme": "cancellith"}),
            encoding="utf-8")
        store = fx_store.FxStore(settings_path=self.tmp / "s2.json",
                                 work_root=self.work)
        self.assertEqual(store.list_effects()["effects"], [])


class TestCreateOpenDuplicate(StoreTestBase):
    def test_create_from_empty_template(self):
        res = self.store.create_effect("demo.fresh", name="Fresh")
        self.assertTrue(res["ok"])
        spec = res["spec"]
        self.assertEqual(spec["id"], "demo.fresh")
        self.assertEqual(spec["name"], "Fresh")
        self.assertEqual(spec["layers"], [])
        self.assertTrue(fx_spec.validate_spec(spec)["valid"])
        wpath = self.work / "cancellith" / "demo.fresh" / "working.json"
        self.assertTrue(wpath.is_file())
        # duplicate id is refused
        with self.assertRaises(fx_store.FxStoreError):
            self.store.create_effect("demo.fresh")
        with self.assertRaises(fx_store.FxStoreError):
            self.store.create_effect("power.align_strike")  # shipped
        with self.assertRaises(fx_store.FxStoreError):
            self.store.create_effect("bad/id")

    def test_open_copies_shipped_into_fx_work(self):
        res = self.store.open_effect("power.align_strike")
        self.assertTrue(res["ok"])
        self.assertEqual(res["spec"], SPEC_A)
        wdir = self.work / "cancellith" / "power.align_strike"
        self.assertTrue((wdir / "working.json").is_file())
        self.assertTrue((wdir / "first_open.json").is_file())
        self.assertTrue((wdir / "art").is_dir())
        with self.assertRaises(KeyError):
            self.store.open_effect("power.nope")

    def test_duplicate_new_id_identical_layers(self):
        res = self.store.duplicate_effect("power.align_strike",
                                          "power.align_strike_copy")
        spec = res["spec"]
        self.assertEqual(spec["id"], "power.align_strike_copy")
        self.assertEqual(spec["layers"], SPEC_A["layers"])
        self.assertEqual(spec["name"], SPEC_A["name"])
        wpath = (self.work / "cancellith" / "power.align_strike_copy"
                 / "working.json")
        self.assertTrue(wpath.is_file())
        # the source is untouched
        self.assertEqual(
            fx_spec.load_spec(self.fx_dir / "power.align_strike.json"),
            SPEC_A)
        with self.assertRaises(fx_store.FxStoreError):
            self.store.duplicate_effect("power.align_strike",
                                        "power.second_hit")

    def test_reset_to_seed_copy(self):
        # edit the working copy first
        self.store.open_effect("power.align_strike")
        wpath = self.work / "cancellith" / "power.align_strike" / "working.json"
        edited = copy.deepcopy(SPEC_A)
        edited["name"] = "Edited"
        wpath.write_text(json.dumps(edited), encoding="utf-8")
        # a seed copy exists -> reset uses it
        seeds = self.fx_dir / "seeds"
        seeds.mkdir()
        seed_spec = copy.deepcopy(SPEC_A)
        seed_spec["name"] = "Seed Name"
        (seeds / "power.align_strike.json").write_text(
            json.dumps(seed_spec), encoding="utf-8")
        res = self.store.reset_effect("power.align_strike")
        self.assertEqual(res["reset_origin"], "seed")
        self.assertEqual(res["spec"]["name"], "Seed Name")
        self.assertEqual(json.loads(wpath.read_text(encoding="utf-8")),
                         seed_spec)

    def test_reset_falls_back_to_first_opened_file(self):
        self.store.open_effect("power.align_strike")  # snapshots first_open
        wpath = self.work / "cancellith" / "power.align_strike" / "working.json"
        edited = copy.deepcopy(SPEC_A)
        edited["duration_budget_ms"] = 999
        wpath.write_text(json.dumps(edited), encoding="utf-8")
        res = self.store.reset_effect("power.align_strike")
        self.assertEqual(res["reset_origin"], "first_open")
        self.assertEqual(res["spec"], SPEC_A)
        # no snapshot, no seed -> error
        self.store.create_effect("demo.noseed")
        with self.assertRaises(fx_store.FxStoreError):
            self.store.reset_effect("demo.noseed")

    def test_save_validates_and_persists(self):
        self.store.open_effect("power.align_strike")
        good = copy.deepcopy(SPEC_A)
        good["name"] = "Saved"
        res = self.store.save_effect("power.align_strike", good)
        self.assertTrue(res["ok"])
        self.assertTrue(res["saved"])
        wpath = self.work / "cancellith" / "power.align_strike" / "working.json"
        reloaded = fx_spec.load_spec(wpath)
        self.assertEqual(reloaded["name"], "Saved")
        # invalid spec is refused and nothing is written
        bad = copy.deepcopy(SPEC_A)
        bad["schema_version"] = 2
        res = self.store.save_effect("power.align_strike", bad)
        self.assertFalse(res["ok"])
        self.assertTrue(res["errors"])
        reloaded = fx_spec.load_spec(wpath)
        self.assertEqual(reloaded["name"], "Saved")
        # id mismatch refused
        with self.assertRaises(fx_store.FxStoreError):
            self.store.save_effect("power.align_strike", SPEC_B)


class TestSettings(unittest.TestCase):
    def test_defaults_when_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = fx_store.FxStore(
                settings_path=Path(tmp) / "missing.json",
                work_root=Path(tmp) / "work")
            s = store.settings()
            self.assertEqual(s["game_repo"], fx_store.DEFAULT_GAME_REPO)
            self.assertEqual(s["theme"], fx_store.DEFAULT_THEME)
            self.assertEqual(s["godot_exe"], fx_store.DEFAULT_GODOT_EXE)

    def test_save_settings_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fx_settings.json"
            store = fx_store.FxStore(settings_path=path,
                                     work_root=Path(tmp) / "work")
            store.save_settings({"game_repo": r"D:\somewhere", "theme": "ash"})
            self.assertTrue(path.is_file())
            s = store.settings()
            self.assertEqual(s["game_repo"], r"D:\somewhere")
            self.assertEqual(s["theme"], "ash")


if __name__ == "__main__":
    unittest.main()