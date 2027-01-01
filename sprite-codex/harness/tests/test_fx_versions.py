# -*- coding: utf-8 -*-
"""FX3: saved versions, restore (undoable) and the JSON diff vs working copy."""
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
import fx_store  # noqa: E402
import fx_versions  # noqa: E402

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


class FxVersionTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxver_test_"))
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

    def post(self, action, **body):
        body.setdefault("id", "power.align_strike")
        return fx_api.handle(self.store, "POST", "/api/fx/" + action,
                             body=body)

    def get(self, action, **query):
        query.setdefault("id", "power.align_strike")
        return fx_api.handle(self.store, "GET", "/api/fx/" + action,
                             query=query)

    def disk(self):
        return json.loads(self.working.read_text(encoding="utf-8"))

    def open_first(self):
        status, data = self.post("open")
        self.assertEqual(status, 200, data)
        return data

    def save_version(self, label):
        status, data = self.post("version_save", label=label)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["saved"], data)
        return data

    def edit(self, action, **body):
        status, data = self.post(action, **body)
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("saved"), data)
        return data


class TestSaveAndList(FxVersionTestBase):
    def test_version_file_naming_and_content(self):
        self.open_first()
        data = self.save_version("before rework")
        name = data["version"]
        self.assertTrue(name.endswith("_before-rework.json"), name)
        path = fx_versions.versions_dir(self.store, "power.align_strike") \
            / name
        self.assertTrue(path.is_file())
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["label"], "before rework")
        self.assertTrue(stored["saved_at"])
        self.assertEqual(stored["spec"], SPEC)

    def test_unknown_fields_survive_a_version(self):
        self.open_first()
        self.edit("layer_field", layer_id="bolt", field="custom_extra",
                  value={"note": "keep me"})
        name = self.save_version("with extras")["version"]
        stored = json.loads((fx_versions.versions_dir(
            self.store, "power.align_strike") / name)
            .read_text(encoding="utf-8"))
        self.assertEqual(stored["spec"]["layers"][0]["custom_extra"],
                         {"note": "keep me"})
        self.assertEqual(stored["spec"]["id"], SPEC["id"])

    def test_list_versions_newest_first(self):
        self.open_first()
        first = self.save_version("one")["version"]
        second = self.save_version("two")["version"]
        status, data = self.get("version_list")
        self.assertEqual(status, 200)
        names = [v["name"] for v in data["versions"]]
        self.assertEqual(sorted(names), sorted([first, second]))
        self.assertEqual(names[0], max(first, second))
        self.assertEqual(data["versions"][0]["label"], "two")
        self.assertTrue(data["versions"][0]["valid"])
        self.assertEqual(data["versions"][0]["layers"], 2)

    def test_list_versions_without_any(self):
        self.open_first()
        status, data = self.get("version_list")
        self.assertEqual(status, 200)
        self.assertEqual(data["versions"], [])

    def test_invalid_name_rejected(self):
        self.open_first()
        status, data = self.post("version_restore", version="../evil")
        self.assertEqual(status, 400)
        self.save_version("baseline")
        status, data = self.post("version_restore", version="nope.json")
        self.assertEqual(status, 400)
        self.assertIn("unknown version", data["error"])
        status, data = self.post("version_restore", label="ghost")
        self.assertEqual(status, 400)
        self.assertIn("no version labelled", data["error"])


class TestRestore(FxVersionTestBase):
    def test_restore_by_name_and_label(self):
        self.open_first()
        name = self.save_version("baseline")["version"]
        self.edit("top_field", field="name", value="Reworked")
        self.edit("layer_add", kind="flash")
        self.assertNotEqual(self.disk()["name"], "Align Strike")
        status, data = self.post("version_restore", version=name)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["restored"])
        self.assertEqual(self.disk()["name"], "Align Strike")
        self.assertEqual(len(self.disk()["layers"]), 2)
        # by label as well
        self.edit("top_field", field="name", value="Again")
        status, data = self.post("version_restore", label="baseline")
        self.assertEqual(status, 200, data)
        self.assertEqual(self.disk()["name"], "Align Strike")

    def test_restore_is_undoable(self):
        self.open_first()
        name = self.save_version("baseline")["version"]
        self.edit("top_field", field="name", value="Reworked")
        self.post("version_restore", version=name)
        self.assertEqual(self.disk()["name"], "Align Strike")
        status, data = self.post("undo")
        self.assertEqual(status, 200, data)
        self.assertIn("restore", data["step"])
        self.assertEqual(self.disk()["name"], "Reworked")
        status, data = self.post("redo")
        self.assertEqual(status, 200, data)
        self.assertEqual(self.disk()["name"], "Align Strike")

    def test_restore_refuses_an_invalid_version(self):
        self.open_first()
        name = self.save_version("baseline")["version"]
        path = fx_versions.versions_dir(self.store, "power.align_strike") \
            / name
        broken = json.loads(path.read_text(encoding="utf-8"))
        broken["spec"]["schema_version"] = 9
        path.write_text(json.dumps(broken), encoding="utf-8")
        status, data = self.post("version_restore", version=name)
        self.assertEqual(status, 200)
        self.assertFalse(data["ok"])
        self.assertTrue(data["errors"])
        self.assertEqual(self.disk()["name"], "Align Strike")  # untouched

    def test_restore_keeps_unknown_fields(self):
        self.open_first()
        self.edit("layer_field", layer_id="bolt", field="custom_extra",
                  value=3)
        name = self.save_version("extras")["version"]
        self.edit("layer_field", layer_id="bolt", field="custom_extra",
                  value=4)
        self.post("version_restore", version=name)
        self.assertEqual(self.disk()["layers"][0]["custom_extra"], 3)


class TestDiff(FxVersionTestBase):
    def test_diff_json_paths(self):
        old = {"a": 1, "layers": [{"id": "x", "color": "#ffffff"}]}
        new = {"a": 2, "layers": [{"id": "x"}]}
        changes = fx_versions.diff_json(old, new)
        ops = {c["path"]: c["op"] for c in changes}
        self.assertEqual(ops, {"a": "changed", "layers[0].color": "removed"})

    def test_diff_version_against_working_copy(self):
        self.open_first()
        name = self.save_version("baseline")["version"]
        status, data = self.post("version_diff", version=name)
        self.assertEqual(status, 200, data)
        self.assertTrue(data["equal"])
        self.assertEqual(data["change_count"], 0)
        self.assertEqual(data["lines"], [])

        self.edit("layer_field", layer_id="bolt", field="color",
                  value="#ff0000")
        self.edit("layer_add", kind="flash")
        self.edit("top_field", field="duration_budget_ms", value=450)
        status, data = self.post("version_diff", version=name)
        self.assertEqual(status, 200, data)
        self.assertFalse(data["equal"])
        ops = {c["path"]: c["op"] for c in data["changes"]}
        self.assertEqual(ops["layers[0].color"], "changed")
        self.assertEqual(ops["duration_budget_ms"], "changed")
        self.assertEqual(ops["layers[2]"], "added")  # the whole new layer
        self.assertTrue(any(line.startswith("~ layers[0].color")
                            for line in data["lines"]))
        by_label = self.post("version_diff", label="baseline")
        self.assertEqual(by_label[0], 200)
        self.assertEqual(by_label[1]["version"], name)

    def test_diff_unknown_version(self):
        self.open_first()
        status, data = self.post("version_diff", version="ghost.json")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()