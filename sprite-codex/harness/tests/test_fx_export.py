# -*- coding: utf-8 -*-
"""FX7: export into the game theme pack - paths, manifest, refusals,
backups and the binding rule.

Everything runs against a temp folder that fakes the game repo: no network,
no generation, no Godot process, and the real repo is never touched.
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
import fx_export  # noqa: E402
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
         "duration_ms": 120, "mode": "sprite", "sprite_art": "fx.bolt"},
        {"id": "hit", "kind": "impact", "start_ms": 120,
         "duration_ms": 80, "flipbook_art": "fx.burst", "frame_count": 4},
        {"id": "scorch", "kind": "residue", "start_ms": 120,
         "duration_ms": 10, "art": "fx.scorch"},
    ],
}
RANGED = {
    "comment": "fake M41 list",
    "sources": [
        {"kind": "power", "id": "align_strike", "damage_type": "alignshear"},
        {"kind": "power", "id": "lease_lock", "damage_type": "clasprise"},
    ],
}


def make_png(path, size=(16, 16), color=(200, 60, 60, 255)):
    from PIL import Image
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path)
    return path


class FxExportTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxexport_test_"))
        self.game = self.tmp / "game"
        self.fx = self.game / "data" / "themes" / "cancellith" / "fx"
        self.fx.mkdir(parents=True)
        (self.fx / "art").mkdir()
        (self.fx / "seeds").mkdir()
        (self.fx / "power.align_strike.json").write_text(
            json.dumps(SPEC), encoding="utf-8")
        (self.fx / "seeds" / "power.align_strike.json").write_text(
            json.dumps(SPEC), encoding="utf-8")
        self.write_manifest({"comment": "shipped manifest",
                             "fx.burst": "fx.burst.png"})
        self.write_bindings({
            "comment": "shipped bindings",
            "power": {"align_strike": "power.align_strike",
                      "lease_lock": "power.align_strike"},
            "weapon": {},
            "damage_type": {}})
        make_png(self.fx / "art" / "fx.burst.png", color=(60, 200, 60, 255))
        (self.game / "data" / "fx_ranged_sources.json").write_text(
            json.dumps(RANGED), encoding="utf-8")
        settings = self.tmp / "fx_settings.json"
        settings.write_text(json.dumps(
            {"game_repo": str(self.game), "theme": "cancellith"}),
            encoding="utf-8")
        self.store = fx_store.FxStore(settings_path=settings,
                                      work_root=self.tmp / "fx_work")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_manifest(self, data):
        (self.fx / "manifest.json").write_text(json.dumps(data, indent=2),
                                               encoding="utf-8")

    def write_bindings(self, data):
        (self.fx / "bindings.json").write_text(json.dumps(data, indent=2),
                                               encoding="utf-8")

    def read_manifest(self):
        return json.loads((self.fx / "manifest.json").read_text("utf-8"))

    def read_bindings(self):
        return json.loads((self.fx / "bindings.json").read_text("utf-8"))

    def open_working(self, spec=None):
        """Open the effect into fx_work and save the given working copy."""
        self.store.open_effect("power.align_strike")
        spec = dict(spec) if spec is not None else dict(SPEC)
        fx_spec.save_spec(spec, self.store.working_path("power.align_strike"))
        return spec

    def choose_art(self, art_id, color=(200, 60, 60, 255)):
        return make_png(self.store.work_dir("power.align_strike") / "art"
                        / f"{art_id}.png", color=color)

    def call(self, method, action, **body):
        if method == "GET":
            query = {k: [str(v)] for k, v in body.items()
                     if not isinstance(v, (list, dict))}
            return fx_api.handle(self.store, "GET", "/api/fx/" + action,
                                 query=query)
        return fx_api.handle(self.store, "POST", "/api/fx/" + action,
                             body=body)
        return fx_api.handle(self.store, "POST", "/api/fx/" + action,
                             body=body)


class TestExportPaths(FxExportTestBase):
    def test_plan_lists_spec_art_and_manifest(self):
        self.open_working()
        self.choose_art("fx.bolt")
        plan = fx_export.plan_export(self.store, ["power.align_strike"])
        self.assertEqual([f["rel"] for f in plan["files"]],
                         ["power.align_strike.json", "art/fx.bolt.png",
                          "art/fx.burst.png", "art/fx.scorch.png",
                          "manifest.json"])
        self.assertTrue(plan["ok"], plan["errors"])
        self.assertEqual(plan["errors"], [])
        spec_file = plan["files"][0]
        self.assertEqual(spec_file["kind"], "spec")
        # nothing edited, but the spec is re-serialised on export, so the
        # bytes on disk differ and the file is rewritten
        self.assertEqual(spec_file["status"], "changed")
        self.assertTrue(spec_file["equal"])
        self.assertEqual(plan["written"], ["power.align_strike.json",
                                           "art/fx.bolt.png",
                                           "manifest.json"])
        self.assertEqual(plan["files"][1]["kind"], "art")
        self.assertEqual(plan["files"][1]["status"], "new")
        # the burst already ships: identical bytes mean no rewrite
        self.assertEqual(plan["files"][2]["status"], "same")
        # no PNG for the residue art anywhere: planned as missing, not written
        self.assertEqual(plan["files"][3]["status"], "missing")
        self.assertIn("manifest.json", plan["written"])
        self.assertNotIn("art/fx.burst.png", plan["written"])
        self.assertNotIn("art/fx.scorch.png", plan["written"])

    def test_unchanged_shipped_files_are_not_rewritten(self):
        # the game re-serialises every shipped spec with indent=2, so an
        # untouched export rewrites nothing
        self.write_manifest({})
        compact = (self.fx / "power.align_strike.json").read_text("utf-8")
        import fx_spec as _spec
        pretty = _spec.to_json(json.loads(compact)) + "\n"
        (self.fx / "power.align_strike.json").write_text(pretty,
                                                         encoding="utf-8")
        (self.fx / "seeds" / "power.align_strike.json").write_text(pretty,
                                                                   encoding="utf-8")
        self.store.open_effect("power.align_strike")
        plan = fx_export.plan_export(self.store, ["power.align_strike"])
        self.assertEqual([f["status"] for f in plan["files"]
                          if f["kind"] == "spec"], ["same"])
        result = fx_export.export(self.store, ["power.align_strike"])
        self.assertTrue(result["ok"], result["errors"])
        # the shipped spec and its art are left byte for byte alone
        self.assertNotIn("power.align_strike.json", result["written"])
        self.assertEqual(
            (self.fx / "power.align_strike.json").read_text("utf-8"), pretty)

    def test_missing_art_is_a_warning_not_an_error(self):
        self.open_working()
        plan = fx_export.plan_export(self.store, ["power.align_strike"])
        self.assertTrue(plan["ok"], plan["errors"])
        self.assertEqual([m["art_id"] for m in plan["missing_art"]],
                         ["fx.bolt", "fx.scorch"])
        self.assertTrue(any("procedural fallback" in w
                            for w in plan["warnings"]))

    def test_export_writes_spec_art_and_manifest(self):
        self.open_working({**SPEC, "name": "Renamed", "seed": False,
                           "duration_budget_ms": 220})
        self.choose_art("fx.bolt", color=(10, 20, 30, 255))
        result = fx_export.export(self.store, ["power.align_strike"])
        self.assertTrue(result["ok"], result["errors"])
        self.assertTrue(result["exported"])
        shipped = json.loads(
            (self.fx / "power.align_strike.json").read_text("utf-8"))
        self.assertEqual(shipped["name"], "Renamed")
        self.assertEqual(shipped["duration_budget_ms"], 220)
        self.assertTrue((self.fx / "art" / "fx.bolt.png").is_file())
        manifest = self.read_manifest()
        self.assertEqual(manifest["fx.bolt"], "fx.bolt.png")
        # shipped entries and the comment survive the merge
        self.assertEqual(manifest["fx.burst"], "fx.burst.png")
        self.assertEqual(manifest["comment"], "shipped manifest")

    def test_seeds_and_other_files_are_never_touched(self):
        self.open_working()
        self.choose_art("fx.bolt")
        before = {p: p.read_bytes() for p in
                  [self.fx / "seeds" / "power.align_strike.json",
                   self.fx / "art" / "fx.burst.png",
                   self.game / "data" / "fx_ranged_sources.json",
                   self.fx / "bindings.json"]}
        fx_export.export(self.store, ["power.align_strike"])
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        self.assertEqual(sorted(p.name for p in (self.fx / "art").iterdir()),
                         ["fx.bolt.png", "fx.burst.png"])

    def test_export_all_writes_every_effect(self):
        self.store.create_effect("demo.extra")
        fx_spec.save_spec(
            {**fx_spec.empty_template("demo.extra"),
             "layers": [{"id": "f", "kind": "flash", "start_ms": 0,
                         "duration_ms": 50, "color": "#ffffff"}]},
            self.store.working_path("demo.extra"))
        plan = fx_export.plan_export(self.store, all_effects=True)
        self.assertIn("power.align_strike.json", plan["written"])
        self.assertIn("demo.extra.json", plan["written"])
        result = fx_export.export(self.store, all_effects=True)
        self.assertTrue(result["ok"], result["errors"])
        self.assertTrue((self.fx / "demo.extra.json").is_file())

    def test_unknown_effect_is_a_key_error(self):
        with self.assertRaises(KeyError):
            fx_export.plan_export(self.store, ["power.nope"])


class TestExportRefusals(FxExportTestBase):
    def test_invalid_spec_refuses_the_whole_export(self):
        self.open_working({**SPEC, "layers": [{"id": "x", "kind": "nope"}]})
        plan = fx_export.plan_export(self.store, ["power.align_strike"])
        self.assertFalse(plan["ok"])
        self.assertTrue(plan["errors"])
        result = fx_export.export(self.store, ["power.align_strike"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["exported"])
        shipped = json.loads(
            (self.fx / "power.align_strike.json").read_text("utf-8"))
        self.assertEqual(shipped["name"], SPEC["name"])
        self.assertFalse(fx_export.backup_root(self.store).exists())

    def test_reserved_fx_names_are_refused(self):
        for reserved in ("manifest", "bindings", "seeds"):
            with self.assertRaises(fx_export.FxExportError):
                fx_export.resolve_ids(self.store, [reserved])

    def test_writes_outside_the_fx_folder_are_refused(self):
        with self.assertRaises(fx_export.FxExportError):
            fx_export._assert_inside_fx(
                self.fx, self.game / "data" / "themes" / "other.json")
        with self.assertRaises(fx_export.FxExportError):
            fx_export._assert_inside_fx(self.fx, self.fx / "seeds" / "x.json")

    def test_export_without_anything_to_do_is_refused(self):
        with self.assertRaises(fx_export.FxExportError):
            fx_export.plan_export(self.store)

    def test_unknown_theme_is_rejected(self):
        with self.assertRaises(fx_store.FxStoreError):
            fx_export.plan_export(self.store, ["power.align_strike"],
                                  theme="not a theme")


class TestExportBackups(FxExportTestBase):
    def test_replaced_files_are_backed_up_next_to_fx_work(self):
        self.open_working({**SPEC, "name": "Edited"})
        self.choose_art("fx.bolt")
        old_manifest = (self.fx / "manifest.json").read_bytes()
        old_spec = (self.fx / "power.align_strike.json").read_bytes()
        result = fx_export.export(self.store, ["power.align_strike"])
        self.assertTrue(result["ok"], result["errors"])
        root = fx_export.backup_root(self.store)
        self.assertTrue(root.is_dir())
        self.assertNotEqual(root, self.fx)
        self.assertNotIn(self.fx, root.parents)
        backed = [p for p in root.rglob("*") if p.is_file()]
        # every file that already existed and is about to be replaced is
        # copied aside first; files left byte for byte alone are not
        self.assertEqual(sorted(p.name for p in backed),
                         ["manifest.json", "power.align_strike.json"])
        by_name = {p.name: p for p in backed}
        # the backups hold exactly what was replaced, outside the repo
        self.assertEqual(by_name["power.align_strike.json"].read_bytes(),
                         old_spec)
        self.assertEqual(by_name["manifest.json"].read_bytes(), old_manifest)
        # the untouched shipped art was not rewritten and needs no backup
        self.assertNotIn("art/fx.burst.png", result["written"])
        for p in backed:
            self.assertTrue(str(p).startswith(str(root)))

    def test_new_files_need_no_backup(self):
        self.store.create_effect("demo.fresh")
        result = fx_export.export(self.store, ["demo.fresh"])
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["backups"], [])

    def test_backup_can_be_switched_off(self):
        self.open_working({**SPEC, "name": "Edited"})
        result = fx_export.export(self.store, ["power.align_strike"],
                                  backup=False)
        self.assertTrue(result["ok"], result["errors"])
        self.assertFalse(fx_export.backup_root(self.store).exists())


class TestBindingRule(FxExportTestBase):
    def test_view_reports_coverage(self):
        view = fx_export.bindings_view(self.store)
        self.assertTrue(view["ok"])
        self.assertEqual(view["unbound_sources"], [])
        self.assertEqual([s["sources"] for s in view["shared_effects"]],
                         [["power.align_strike", "power.lease_lock"]])
        self.assertTrue(view["rule_errors"])

    def test_setting_a_binding_writes_bindings_json(self):
        self.store.create_effect("power.lease_lock")
        result = fx_export.set_binding(self.store, "power", "lease_lock",
                                       "power.lease_lock")
        self.assertTrue(result["ok"], result["errors"])
        self.assertTrue(result["written"])
        bindings = self.read_bindings()
        self.assertEqual(bindings["power"]["lease_lock"], "power.lease_lock")
        # the shipped comment and the other maps survive
        self.assertEqual(bindings["comment"], "shipped bindings")
        self.assertEqual(bindings["weapon"], {})

    def test_two_ranged_sources_may_not_share_an_effect(self):
        self.store.create_effect("power.shared")
        result = fx_export.set_binding(self.store, "power", "lease_lock",
                                       "power.align_strike")
        self.assertFalse(result["ok"])
        self.assertTrue(any("share the effect" in e
                            for e in result["errors"]))
        self.assertEqual(self.read_bindings()["power"]["lease_lock"],
                         "power.align_strike")

    def test_a_ranged_source_may_not_lose_its_effect(self):
        result = fx_export.clear_binding(self.store, "power", "lease_lock")
        self.assertFalse(result["ok"])
        self.assertTrue(any("would have no effect" in e
                            for e in result["errors"]))
        self.assertEqual(self.read_bindings()["power"]["lease_lock"],
                         "power.align_strike")

    def test_an_unranged_source_may_be_cleared(self):
        # align_strike keeps its effect; lease_lock points at another effect
        # and some_other_power is not in the game's ranged source list at all
        self.write_bindings({"power": {
            "align_strike": "power.align_strike",
            "lease_lock": "power.lease_lock",
            "some_other_power": "power.other"},
            "weapon": {}, "damage_type": {}})
        result = fx_export.clear_binding(self.store, "power",
                                         "some_other_power")
        self.assertTrue(result["ok"], result["errors"])
        self.assertNotIn("some_other_power", self.read_bindings()["power"])

    def test_dry_run_writes_nothing(self):
        self.store.create_effect("power.lease_lock")
        result = fx_export.set_binding(self.store, "power", "lease_lock",
                                       "power.lease_lock", dry_run=True)
        self.assertTrue(result["ok"], result["errors"])
        self.assertFalse(result["written"])
        # the file on disk still holds the shipped binding
        self.assertEqual(self.read_bindings()["power"]["lease_lock"],
                         "power.align_strike")

    def test_binding_to_an_unknown_effect_is_a_key_error(self):
        with self.assertRaises(KeyError):
            fx_export.set_binding(self.store, "power", "lease_lock",
                                  "power.nope")

    def test_bad_kind_and_source_are_rejected(self):
        with self.assertRaises(fx_export.FxExportError):
            fx_export.set_binding(self.store, "spell", "lease_lock",
                                  "power.align_strike")
        with self.assertRaises(fx_export.FxExportError):
            fx_export.set_binding(self.store, "power", "../escape",
                                  "power.align_strike")

    def test_binding_change_is_listed_in_the_export_plan(self):
        self.store.create_effect("power.lease_lock")
        plan = fx_export.plan_export(
            self.store, ["power.lease_lock"],
            binding={"kind": "power", "source": "lease_lock",
                     "effect": "power.lease_lock"})
        self.assertTrue(plan["ok"], plan["errors"])
        self.assertIn("bindings", [f["kind"] for f in plan["files"]])


class TestExportRoutes(FxExportTestBase):
    def test_plan_and_export_routes(self):
        self.open_working()
        self.choose_art("fx.bolt")
        status, plan = self.call("GET", "export_plan",
                                 ids="power.align_strike")
        self.assertEqual(status, 200, plan)
        self.assertTrue(plan["ok"], plan["errors"])
        status, result = self.call("POST", "export",
                                   ids=["power.align_strike"])
        self.assertEqual(status, 200, result)
        self.assertTrue(result["exported"], result["errors"])
        self.assertTrue((self.fx / "art" / "fx.bolt.png").is_file())

    def test_all_flag_route(self):
        status, result = self.call("POST", "export", all="1")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["effects"], ["power.align_strike"])

    def test_invalid_export_reports_the_errors(self):
        self.open_working({**SPEC, "layers": [{"id": "x", "kind": "nope"}]})
        status, result = self.call("POST", "export", id="power.align_strike")
        self.assertEqual(status, 200, result)
        self.assertFalse(result["exported"])
        self.assertTrue(result["errors"])

    def test_unknown_effect_route_is_404(self):
        status, data = self.call("POST", "export", id="power.nope")
        self.assertEqual(status, 404)

    def test_binding_routes(self):
        status, view = self.call("GET", "bindings")
        self.assertEqual(status, 200, view)
        self.assertEqual(view["bindings"]["power"]["align_strike"],
                         "power.align_strike")
        self.store.create_effect("power.lease_lock")
        status, result = self.call("POST", "bind_set", kind="power",
                                   source="lease_lock",
                                   effect="power.lease_lock")
        self.assertEqual(status, 200, result)
        self.assertTrue(result["written"])
        status, result = self.call("POST", "bind_set", kind="power",
                                   source="align_strike",
                                   effect="power.lease_lock")
        self.assertEqual(status, 200, result)
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])

    def test_reserved_id_route_is_400(self):
        status, data = self.call("POST", "export", id="manifest")
        self.assertEqual(status, 400)
        self.assertIn("reserved", data["error"])


if __name__ == "__main__":
    unittest.main()