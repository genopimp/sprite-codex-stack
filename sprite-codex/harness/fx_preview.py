# -*- coding: utf-8 -*-
"""FX4: preview an open effect in the game's Godot FX scene, with live reload.

"Preview in Godot" points the game's preview scene (M43) at the working copy:

    <godot exe> --path <game repo>\\godot res://tools/fx_preview.tscn --
        --fx-spec <fx_work>/<theme>/<id>/working.json
        --fx-theme <theme>
        --fx-art-dir <fx_work>/<theme>/<id>/art

The scene watches the spec file and the art folder, so every edit, undo, redo,
version restore and art change reloads it within about a second as long as the
write is atomic (fx_spec.write_text_atomic: temp file + os.replace). This module
never writes into the game repo and only ever stops a Godot process it started
itself (tracked by pid, per effect).

Theme independence: the Godot exe, the Godot project folder and the preview
scene come from fx_settings.json (see fx_store.FxStore.settings), never from
hardcoded paths here.
"""
from __future__ import annotations

import datetime
import json
import os
import subprocess
from pathlib import Path

import fx_spec

DEFAULT_PREVIEW_SCENE = "res://tools/fx_preview.tscn"
DEFAULT_PROJECT_SUBDIR = "godot"   # the Godot project inside the game repo
STATE_FILE = "preview_state.json"  # per-effect preview status, in fx_work
RELOAD_POLL_SECONDS = 1.0          # the scene reloads well inside this
_BUILD_TAIL = 4000                 # chars of build output kept for the UI


class FxPreviewError(Exception):
    """User-facing preview error (nothing configured, unknown effect, ...)."""


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------- status state
# The status line shows "preview running or not, last write time, last
# validation error". The last two survive a server restart because every edit
# records them next to the working copy in fx_work/.../preview_state.json.
def state_path(store, effect_id, theme=None) -> Path:
    return store.work_dir(effect_id, theme) / STATE_FILE


def _load_state(store, effect_id, theme=None) -> dict:
    path = state_path(store, effect_id, theme)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(store, effect_id, theme=None, updates=None) -> dict:
    state = _load_state(store, effect_id, theme)
    state.update(updates or {})
    fx_spec.write_text_atomic(
        state_path(store, effect_id, theme),
        json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    return state


def _file_stamp(store, effect_id, theme=None):
    """mtime of working.json - the timestamp the preview scene watches."""
    path = store.working_path(effect_id, theme)
    try:
        return datetime.datetime.fromtimestamp(
            path.stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return None


def get_state(store, effect_id, theme=None) -> dict:
    """Preview status bits for one effect (never raises)."""
    try:
        state = _load_state(store, effect_id, theme)
        state["id"] = effect_id
        state["last_write"] = state.get("last_write") or \
            _file_stamp(store, effect_id, theme)
        return state
    except Exception:                                   # pragma: no cover
        return {"id": effect_id}


def note_write(store, effect_id, theme=None, error=None) -> dict:
    """Record a good working.json write; clears the last validation error.

    Called after every edit, undo, redo, reset and version restore, so the
    status line and the reload time stay truthful. Never breaks an edit.
    """
    try:
        writes = int(_load_state(store, effect_id, theme).get("writes") or 0)
        return _save_state(store, effect_id, theme, {
            "last_write": _now(), "writes": writes + 1,
            "last_error": error, "last_error_at": None})
    except Exception:                                   # pragma: no cover
        return {}


def note_error(store, effect_id, theme=None, errors=None) -> dict:
    """Record the validation errors of a rejected edit."""
    if isinstance(errors, (list, tuple)):
        errors = "; ".join(str(e) for e in errors)
    try:
        return _save_state(store, effect_id, theme, {
            "last_error": str(errors) if errors else None,
            "last_error_at": _now() if errors else None})
    except Exception:                                   # pragma: no cover
        return {}


def note_preview(store, effect_id, theme=None, pid=None, command=None) -> dict:
    """Remember (or forget) the Godot process this tuner started for one effect."""
    return _save_state(store, effect_id, theme, {
        "preview": {"pid": int(pid), "started": _now(),
                    "command": list(command or [])} if pid else None})
# ---------------------------------------------------------- launchers
class BaseLauncher:
    """Process interface the runner uses; tests substitute a fake."""

    def start(self, argv, cwd=None) -> int:
        raise NotImplementedError

    def alive(self, pid) -> bool:
        raise NotImplementedError

    def terminate(self, pid) -> bool:
        raise NotImplementedError

    def run(self, argv, cwd=None):
        raise NotImplementedError


class SubprocessLauncher(BaseLauncher):
    """Real launcher: detached Godot window, pid kept for Stop Preview."""

    def start(self, argv, cwd=None) -> int:
        flags = 0
        if os.name == "nt":
            flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) |
                     getattr(subprocess, "DETACHED_PROCESS", 0))
        proc = subprocess.Popen(
            [str(a) for a in argv], cwd=cwd, creationflags=flags,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        return int(proc.pid)

    def alive(self, pid) -> bool:
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        if os.name != "nt":
            try:
                os.kill(pid, 0)
            except OSError:
                return False
            return True
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    def terminate(self, pid) -> bool:
        """Kill the process tree we started - and nothing else."""
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        cmd = (["taskkill", "/PID", str(pid), "/T", "/F"] if os.name == "nt"
               else ["kill", "-TERM", str(pid)])
        try:
            done = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=15)
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode == 0

    def run(self, argv, cwd=None):
        try:
            done = subprocess.run([str(a) for a in argv], cwd=cwd,
                                  capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, str(exc)
        return int(done.returncode), (done.stdout or "") + (done.stderr or "")
# ---------------------------------------------------------- the runner
class GodotPreview:
    """Launch, reuse, stop and report on the game's FX preview process."""

    def __init__(self, store, launcher=None):
        self.store = store
        self.launcher = launcher or SubprocessLauncher()
        self.last_build = None

    # -- settings-derived paths (never hardcoded in logic) ---------------
    def settings(self) -> dict:
        return self.store.settings()

    def godot_exe(self) -> str:
        return str(self.settings().get("godot_exe") or "").strip()

    def project_dir(self) -> Path:
        """The Godot project folder inside the game repo (<repo>/godot)."""
        stored = str(self.settings().get("godot_project_dir") or "").strip()
        if stored:
            return Path(stored)
        return Path(self.settings().get("game_repo") or "") / \
            DEFAULT_PROJECT_SUBDIR

    def scene(self) -> str:
        return str(self.settings().get("preview_scene")
                   or DEFAULT_PREVIEW_SCENE).strip()

    def theme_of(self, theme=None) -> str:
        return str(theme or self.settings().get("theme") or "")

    def art_dir(self, effect_id, theme=None) -> Path:
        return self.store.work_dir(effect_id, theme) / "art"

    # -- command line ----------------------------------------------------
    def ensure_working(self, effect_id, theme=None) -> Path:
        """working.json for the preview; a shipped effect is opened on demand."""
        theme = self.theme_of(theme)
        path = self.store.working_path(effect_id, theme)
        if not path.is_file():
            try:
                self.store.open_effect(effect_id, theme)
            except KeyError:
                raise FxPreviewError(
                    f"cannot preview unknown effect '{effect_id}'") from None
            except fx_spec.FxSpecError as exc:
                raise FxPreviewError(f"cannot preview: {exc}") from exc
        if not path.is_file():
            raise FxPreviewError(f"no working copy for effect '{effect_id}'")
        return path

    # -- process state ---------------------------------------------------
    def recorded_pid(self, effect_id, theme=None):
        preview = get_state(self.store, effect_id, theme).get("preview")
        if not isinstance(preview, dict):
            return None
        try:
            pid = int(preview.get("pid") or 0)
        except (TypeError, ValueError):
            return None
        return pid if pid > 0 else None

    def _running_pid(self, effect_id, theme=None):
        """Our own preview pid for this effect, or None when it is gone."""
        pid = self.recorded_pid(effect_id, theme)
        if pid and self.launcher.alive(pid):
            return pid
        return None

    def status(self, effect_id, theme=None, reused=False, started=False) -> dict:
        theme = self.theme_of(theme)
        state = get_state(self.store, effect_id, theme)
        pid = self._running_pid(effect_id, theme)
        command = []
        preview = state.get("preview")
        if isinstance(preview, dict):
            command = list(preview.get("command") or [])
        try:
            working = str(self.store.working_path(effect_id, theme))
        except Exception:                               # pragma: no cover
            working = None
        return {
            "ok": True, "id": effect_id, "theme": theme,
            "running": bool(pid), "pid": pid,
            "started": bool(started), "reused": bool(reused),
            "scene": self.scene(),
            "godot_exe": self.godot_exe(),
            "project_dir": str(self.project_dir()),
            "command": command,
            "working_path": working,
            "art_dir": str(self.art_dir(effect_id, theme)),
            "last_write": state.get("last_write") or _file_stamp(
                self.store, effect_id, theme),
            "last_error": state.get("last_error"),
            "reload_seconds": RELOAD_POLL_SECONDS,
        }

    # -- operations ------------------------------------------------------
    def start(self, effect_id, theme=None) -> dict:
        """Launch the preview scene, or reuse it when it is still open."""
        theme = self.theme_of(theme)
        argv = self.command(effect_id, theme)
        if self._running_pid(effect_id, theme):
            return self.status(effect_id, theme, reused=True)
        project = self.project_dir()
        cwd = str(project) if Path(project).is_dir() else None
        pid = self.launcher.start(argv, cwd=cwd)
        note_preview(self.store, effect_id, theme, pid, argv)
        return self.status(effect_id, theme, started=True)

    def stop(self, effect_id, theme=None) -> dict:
        """Close the preview this tuner started for this effect, nothing else."""
        theme = self.theme_of(theme)
        pid = self.recorded_pid(effect_id, theme)
        stopped = False
        if pid and self.launcher.alive(pid):
            stopped = bool(self.launcher.terminate(pid))
        if pid:
            note_preview(self.store, effect_id, theme, None)
        result = self.status(effect_id, theme)
        result["stopped"] = stopped
        result["pid_stopped"] = pid
        return result

    def reload(self, effect_id, theme=None) -> dict:
        """Rewrite working.json atomically so the scene picks the edit up."""
        theme = self.theme_of(theme)
        spec_path = self.ensure_working(effect_id, theme)
        try:
            spec = fx_spec.load_spec(spec_path)
        except fx_spec.FxSpecError as exc:
            note_error(self.store, effect_id, theme, [str(exc)])
            raise FxPreviewError(f"working copy is invalid: {exc}") from exc
        fx_spec.save_spec(spec, spec_path)  # temp file + replace: never half
        note_write(self.store, effect_id, theme)
        return self.status(effect_id, theme)

    # -- optional dotnet build (only ever from a button) -----------------
    def build_command(self) -> list:
        return ["dotnet", "build", str(self.project_dir())]

    def build(self) -> dict:
        """Run dotnet build on the game project. Never automatic."""
        argv = self.build_command()
        code, output = self.launcher.run(argv, cwd=str(self.project_dir()))
        output = (output or "")[-_BUILD_TAIL:]
        self.last_build = {"ok": code == 0, "returncode": code, "at": _now()}
        return {"ok": code == 0, "command": argv, "returncode": code,
                "output": output, "at": self.last_build["at"]}

    def command(self, effect_id, theme=None) -> list:
        """The exact Godot command line for this effect's working copy."""
        theme = self.theme_of(theme)
        spec_path = self.ensure_working(effect_id, theme)
        art = self.art_dir(effect_id, theme)
        art.mkdir(parents=True, exist_ok=True)
        exe = self.godot_exe()
        if not exe:
            raise FxPreviewError("no Godot executable configured "
                                 "(fx_settings.json: godot_exe)")
        return [exe, "--path", str(self.project_dir()), self.scene(),
                "--", "--fx-spec", str(spec_path),
                "--fx-theme", theme, "--fx-art-dir", str(art)]