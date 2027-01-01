# -*- coding: utf-8 -*-
"""FX4: Godot preview tests with a fake launcher - no Godot, no network.

Covers the launch command line, reuse while running, atomic working.json
writes, stop only our own pid, the status line, and the /api/fx preview routes.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import fx_api  # noqa: E402
import fx_edit  # noqa: E402
import fx_history  # noqa: E402
import fx_preview  # noqa: E402
import fx_spec  # noqa: E402
import fx_store  # noqa: E402
import fx_versions  # noqa: E402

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
    ],
}
SPEC_B = dict(SPEC_A, id="power.second_shot", name="Second Shot")


class FakeLauncher(fx_preview.BaseLauncher):
    """Records what would have been started; never spawns anything."""

    def __init__(self, alive=None):
        self.started = []          # (argv, cwd)
        self.terminated = []
        self.runs = []
        self.next_pid = 4242
        self.alive_pids = set(alive or ())

    def start(self, argv, cwd=None) -> int:
        self.started.append((list(argv), cwd))
        self.next_pid += 1
        pid = self.next_pid
        self.alive_pids.add(pid)
        return pid

    def alive(self, pid) -> bool:
        try:
            return int(pid) in self.alive_pids
        except (TypeError, ValueError):
            return False

    def terminate(self, pid) -> bool:
        self.terminated.append(int(pid))
        self.alive_pids.discard(int(pid))
        return True

    def run(self, argv, cwd=None):
        self.runs.append((list(argv), cwd))
        return 0, "Build succeeded."

    @property
    def last_argv(self):
        return self.started[-1][0]


class FxPreviewTestBase(unittest.TestCase):
    """One fake game repo and one fake launcher per test case."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fxpreview_test_"))
        self.game = self.tmp / "game"
        self.fx_dir = self.game / "data" / "themes" / "cancellith" / "fx"
        self.fx_dir.mkdir(parents=True)
        (self.game / "godot").mkdir(parents=True, exist_ok=True)
        for spec in (SPEC_A, SPEC_B):
            (self.fx_dir / f"{spec['id']}.json").write_text(
                json.dumps(spec), encoding="utf-8")
        self.launcher = FakeLauncher()
        settings = self.tmp / "fx_settings.json"
        settings.write_text(json.dumps({
            "game_repo": str(self.game),
            "theme": "cancellith",
            "godot_exe": str(self.tmp / "godot_console.exe"),
        }), encoding="utf-8")
        self.store = fx_store.FxStore(settings_path=settings,
                                      work_root=self.tmp / "fx_work",
                                      preview_launcher=self.launcher)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def work_dir(self, effect_id="power.align_strike"):
        return self.store.work_dir(effect_id)

    def working_path(self, effect_id="power.align_strike"):
        return self.store.working_path(effect_id)
class TestPreviewCommand(FxPreviewTestBase):
    def test_command_arguments(self):
        argv = self.store.preview.command("power.align_strike")
        expected = [
            str(self.store.settings()["godot_exe"]),
            "--path", str(self.game / "godot"),
            "res://tools/fx_preview.tscn",
            "--",
            "--fx-spec", str(self.working_path()),
            "--fx-theme", "cancellith",
            "--fx-art-dir", str(self.work_dir() / "art"),
        ]
        self.assertEqual(argv, expected)
        # the art folder it points at exists, and so does the working copy
        self.assertTrue((self.work_dir() / "art").is_dir())
        self.assertTrue(self.working_path().is_file())

    def test_command_opens_a_shipped_effect_on_demand(self):
        self.assertFalse(self.working_path().exists())
        self.store.preview.command("power.align_strike")
        spec = fx_spec.load_spec(self.working_path())
        self.assertEqual(spec["name"], "Align Strike")

    def test_unknown_effect_and_missing_exe(self):
        with self.assertRaises(fx_preview.FxPreviewError):
            self.store.preview.start("power.nope")
        self.store.preview.godot_exe = lambda: ""   # nothing configured
        with self.assertRaises(fx_preview.FxPreviewError):
            self.store.preview.command("power.align_strike")

    def test_settings_carry_the_preview_options(self):
        settings = self.store.settings()
        self.assertEqual(settings["preview_scene"],
                         fx_preview.DEFAULT_PREVIEW_SCENE)
        self.assertEqual(self.store.preview.project_dir(),
                         self.game / "godot")
        self.assertEqual(self.store.preview.build_command(),
                         ["dotnet", "build",
                          str(self.game / "godot")])


class TestPreviewProcess(FxPreviewTestBase):
    def test_start_launches_and_second_start_reuses(self):
        first = self.store.preview.start("power.align_strike")
        self.assertTrue(first["running"])
        self.assertTrue(first["started"])
        self.assertFalse(first["reused"])
        self.assertEqual(len(self.launcher.started), 1)
        second = self.store.preview.start("power.align_strike")
        self.assertTrue(second["running"])
        self.assertTrue(second["reused"])
        self.assertFalse(second["started"])
        self.assertEqual(len(self.launcher.started), 1)
        self.assertEqual(first["pid"], second["pid"])

    def test_start_again_after_the_process_is_gone(self):
        first = self.store.preview.start("power.align_strike")
        self.launcher.alive_pids.discard(first["pid"])  # window was closed
        again = self.store.preview.start("power.align_strike")
        self.assertEqual(len(self.launcher.started), 2)
        self.assertNotEqual(first["pid"], again["pid"])

    def test_stop_closes_only_the_process_we_started(self):
        mine = self.store.preview.start("power.align_strike")["pid"]
        theirs = 999999              # some other (game or autoplay) process
        self.launcher.alive_pids.add(theirs)
        result = self.store.preview.stop("power.align_strike")
        self.assertTrue(result["stopped"])
        self.assertEqual(self.launcher.terminated, [mine])
        self.assertNotIn(theirs, self.launcher.terminated)
        self.assertFalse(self.store.preview.status("power.align_strike")
                         ["running"])

    def test_stop_without_a_preview_touches_nothing(self):
        self.launcher.alive_pids.add(4321)
        result = self.store.preview.stop("power.align_strike")
        self.assertFalse(result["stopped"])
        self.assertIsNone(result["pid_stopped"])
        self.assertEqual(self.launcher.terminated, [])
    def test_status_reports_running_and_last_write(self):
        status = self.store.preview.status("power.align_strike")
        self.assertFalse(status["running"])
        self.assertIsNone(status["pid"])
        self.store.preview.start("power.align_strike")
        status = self.store.preview.status("power.align_strike")
        self.assertTrue(status["running"])
        self.assertTrue(status["last_write"])
        self.assertIsNone(status["last_error"])
        self.assertEqual(status["theme"], "cancellith")
        self.assertIn("--fx-spec", status["command"])

    def test_build_only_runs_when_asked(self):
        self.store.preview.start("power.align_strike")
        self.assertEqual(self.launcher.runs, [])
        result = self.store.preview.build()
        self.assertTrue(result["ok"])
        self.assertEqual(len(self.launcher.runs), 1)
        self.assertEqual(self.launcher.runs[0][0],
                         ["dotnet", "build",
                          str(self.game / "godot")])

    def test_reload_rewrites_working_json(self):
        self.store.preview.start("power.align_strike")
        status = self.store.preview.reload("power.align_strike")
        self.assertTrue(status["ok"])
        spec = fx_spec.load_spec(self.working_path())
        self.assertEqual(spec["id"], "power.align_strike")


class TestAtomicWrite(FxPreviewTestBase):
    def test_reload_never_leaves_a_half_file(self):
        self.store.preview.start("power.align_strike")
        before = self.working_path().read_text(encoding="utf-8")
        real_replace = os.replace

        def boom(src, dst):
            raise OSError("replace failed")

        os.replace = boom
        try:
            with self.assertRaises(OSError):
                fx_spec.save_spec({"id": "half"}, self.working_path())
        finally:
            os.replace = real_replace
        # the preview still finds the last good file, and no temp leftovers
        self.assertEqual(self.working_path().read_text(encoding="utf-8"),
                         before)
        leftovers = [p.name for p in self.work_dir().iterdir()
                     if p.name.startswith(".fx_")]
        self.assertEqual(leftovers, [])
        self.store.preview.reload("power.align_strike")
        self.assertEqual(fx_spec.load_spec(self.working_path())["id"],
                         "power.align_strike")


class TestLiveReloadHooks(FxPreviewTestBase):
    def test_edit_and_undo_stamp_the_last_write(self):
        self.store.preview.start("power.align_strike")
        first = fx_preview.get_state(self.store, "power.align_strike")
        self.assertTrue(first["last_write"])
        fx_edit.set_top_field(self.store, "power.align_strike", "name",
                              "Renamed")
        after = fx_preview.get_state(self.store, "power.align_strike")
        self.assertTrue(after["last_write"])
        self.assertGreaterEqual(after["writes"], first.get("writes", 0) + 1)
        fx_history.undo(self.store, "power.align_strike")
        self.assertEqual(
            fx_spec.load_spec(self.working_path())["name"], "Align Strike")

    def test_version_restore_stamps_the_last_write(self):
        fx_versions.save_version(self.store, "power.align_strike", label="v1")
        fx_edit.set_top_field(self.store, "power.align_strike", "name",
                              "Renamed")
        fx_versions.restore_version(self.store, "power.align_strike",
                                    label="v1")
        state = fx_preview.get_state(self.store, "power.align_strike")
        self.assertTrue(state["last_write"])
        self.assertEqual(
            fx_spec.load_spec(self.working_path())["name"], "Align Strike")

    def test_rejected_edit_shows_up_as_last_error(self):
        self.store.preview.start("power.align_strike")
        bad = json.loads(json.dumps(SPEC_A))
        bad["schema_version"] = 7
        result = self.store.save_effect("power.align_strike", bad)
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])
        state = fx_preview.get_state(self.store, "power.align_strike")
        self.assertTrue(state["last_error"])
        # a good edit clears it again
        good = json.loads(json.dumps(SPEC_A))
        good["name"] = "Again"
        self.store.save_effect("power.align_strike", good)
        state = fx_preview.get_state(self.store, "power.align_strike")
        self.assertIsNone(state["last_error"])
        self.assertEqual(
            fx_spec.load_spec(self.working_path())["name"], "Again")

    def test_state_survives_a_new_store_instance(self):
        self.store.preview.start("power.align_strike")
        pid = self.store.preview.status("power.align_strike")["pid"]
        again = fx_store.FxStore(
            settings_path=self.store.settings_path,
            work_root=self.store.work_root,
            preview_launcher=FakeLauncher(alive={pid}))
        status = again.preview.status("power.align_strike")
        self.assertTrue(status["running"])
        self.assertEqual(status["pid"], pid)
class TestPreviewRoutes(FxPreviewTestBase):
    def call(self, method, action, body=None):
        return fx_api.handle(self.store, method, "/api/fx/" + action,
                             body=body or {})

    def test_start_status_stop_cycle(self):
        status, data = self.call("GET", "preview_status",
                                 {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertFalse(data["running"])
        status, data = self.call("POST", "preview_start",
                                 {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertTrue(data["running"])
        status, data = self.call("POST", "preview_start",
                                 {"id": "power.align_strike"})
        self.assertTrue(data["reused"])
        status, data = self.call("GET", "preview_command",
                                 {"id": "power.align_strike"})
        self.assertIn("--fx-art-dir", data["command"])
        status, data = self.call("POST", "preview_stop",
                                 {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertTrue(data["stopped"])
        status, data = self.call("GET", "preview_status",
                                 {"id": "power.align_strike"})
        self.assertFalse(data["running"])

    def test_unknown_effect_is_404(self):
        status, data = self.call("POST", "preview_start", {"id": "power.nope"})
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_reload_route(self):
        status, data = self.call("POST", "preview_reload",
                                 {"id": "power.align_strike"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])


if __name__ == "__main__":
    unittest.main()