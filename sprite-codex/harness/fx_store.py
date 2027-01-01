# -*- coding: utf-8 -*-
"""FX1: effect library and working-folder store for the Tuner tab.

Theme independent: the game repo path, theme id and Godot exe come from
fx_settings.json (harness folder, gitignored, with defaults), never from
hardcoded paths in logic. Working copies live in
harness/fx_work/<theme>/<effect_id>/ (working.json, first_open.json, art/).
Never writes into the game repo.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import fx_history
import fx_preview
import fx_spec

HARNESS_DIR = Path(__file__).resolve().parent

DEFAULT_GAME_REPO = r"C:\Users\edwar\development\cancellith-alpha"
DEFAULT_THEME = "cancellith"
DEFAULT_GODOT_EXE = (r"C:\Users\edwar\tools\godot-dotnet"
                     r"\Godot_v4.8-stable_mono_win64"
                     r"\Godot_v4.8-stable_mono_win64_console.exe")
# FX4: the Godot project sits in a subfolder of the game repo, and the preview
# scene lives in it; both stay settings so no Cancellith path is hardcoded.
DEFAULT_GODOT_PROJECT_DIR = ""   # empty: <game_repo>/godot (see fx_preview)
DEFAULT_PREVIEW_SCENE = fx_preview.DEFAULT_PREVIEW_SCENE
DEFAULT_SETTINGS_PATH = HARNESS_DIR / "fx_settings.json"
DEFAULT_WORK_ROOT = HARNESS_DIR / "fx_work"
SETTING_KEYS = ("game_repo", "theme", "godot_exe", "godot_project_dir",
                "preview_scene")

THEME_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
EFFECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# files in the theme fx folder that are not effect specs
RESERVED_FX_FILES = {"manifest.json", "bindings.json"}


class FxStoreError(Exception):
    """User-facing store error (bad id, unknown effect, ...)."""


def check_effect_id(effect_id) -> str:
    effect_id = str(effect_id or "").strip()
    if not EFFECT_ID_RE.match(effect_id) or ".." in effect_id:
        raise FxStoreError(
            f"invalid effect id '{effect_id}' "
            "(letters, digits, dot, dash, underscore; max 64 chars)")
    return effect_id


def check_theme(theme) -> str:
    theme = str(theme or "").strip()
    if not THEME_RE.match(theme):
        raise FxStoreError(f"invalid theme id '{theme}'")
    return theme


class FxStore:
    def __init__(self, settings_path=None, work_root=None,
                 preview_launcher=None):
        self.settings_path = (Path(settings_path) if settings_path
                              else DEFAULT_SETTINGS_PATH)
        self.work_root = (Path(work_root) if work_root
                          else DEFAULT_WORK_ROOT)
        # FX4: launches and tracks the Godot preview process. Tests inject a
        # fake launcher so nothing real is ever started.
        self.preview = fx_preview.GodotPreview(self, launcher=preview_launcher)
        # FX6: art generation jobs, created lazily (avoids an import cycle).
        self._artgen = None

    @property
    def artgen(self):
        """The FX6 ArtGenerator for this store (lazy import, no cycle)."""
        if self._artgen is None:
            import fx_artgen
            self._artgen = fx_artgen.ArtGenerator(self)
        return self._artgen

    # -- settings ------------------------------------------------------
    def settings(self) -> dict:
        stored = {}
        if self.settings_path.is_file():
            try:
                data = json.loads(
                    self.settings_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    stored = data
            except (json.JSONDecodeError, OSError):
                stored = {}
        game_repo = str(stored.get("game_repo") or DEFAULT_GAME_REPO)
        theme = str(stored.get("theme") or DEFAULT_THEME)
        godot_exe = str(stored.get("godot_exe") or DEFAULT_GODOT_EXE)
        project_dir = str(stored.get("godot_project_dir")
                          or DEFAULT_GODOT_PROJECT_DIR)
        scene = str(stored.get("preview_scene") or DEFAULT_PREVIEW_SCENE)
        data = {"game_repo": game_repo, "theme": theme,
                "godot_exe": godot_exe, "godot_project_dir": project_dir,
                "preview_scene": scene}
        data.update({
            "settings_file": str(self.settings_path),
            "work_root": str(self.work_root),
            "defaults": {"game_repo": DEFAULT_GAME_REPO,
                         "theme": DEFAULT_THEME,
                         "godot_exe": DEFAULT_GODOT_EXE,
                         "godot_project_dir": DEFAULT_GODOT_PROJECT_DIR,
                         "preview_scene": DEFAULT_PREVIEW_SCENE},
        })
        return data

    def save_settings(self, updates: dict) -> dict:
        current = self.settings()
        for key in SETTING_KEYS:
            if key in updates and updates[key] is not None:
                current[key] = str(updates[key]).strip() or current[key]
        data = {k: current[k] for k in SETTING_KEYS}
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        fx_spec.write_text_atomic(
            self.settings_path, json.dumps(data, indent=2) + "\n")
        return self.settings()

    # -- paths ---------------------------------------------------------
    def theme_fx_dir(self, theme=None) -> Path:
        theme = check_theme(theme or self.settings()["theme"])
        repo = Path(self.settings()["game_repo"])
        return repo / "data" / "themes" / theme / "fx"

    def seeds_dir(self, theme=None) -> Path:
        return self.theme_fx_dir(theme) / "seeds"

    def manifest_path(self, theme=None) -> Path:
        return self.theme_fx_dir(theme) / "manifest.json"

    def work_dir(self, effect_id, theme=None) -> Path:
        effect_id = check_effect_id(effect_id)
        theme = check_theme(theme or self.settings()["theme"])
        return self.work_root / theme / effect_id

    def working_path(self, effect_id, theme=None) -> Path:
        return self.work_dir(effect_id, theme) / "working.json"

    def shipped_path(self, effect_id, theme=None) -> Path:
        effect_id = check_effect_id(effect_id)
        return self.theme_fx_dir(theme) / f"{effect_id}.json"

    def _known_art_ids(self, theme=None):
        return fx_spec.load_manifest_art_ids(self.manifest_path(theme))

    def _load_any(self, effect_id, theme=None) -> dict:
        """Working copy if present, else the shipped file. KeyError if none."""
        wpath = self.working_path(effect_id, theme)
        if wpath.is_file():
            return fx_spec.load_spec(wpath)
        spath = self.shipped_path(effect_id, theme)
        if spath.is_file():
            return fx_spec.load_spec(spath)
        raise KeyError(effect_id)

    def _open_result(self, effect_id, spec, theme) -> dict:
        return {
            "ok": True,
            "id": effect_id,
            "theme": theme,
            "spec": spec,
            "validation": fx_spec.validate_spec(
                spec, self._known_art_ids(theme)),
            "working_path": str(self.working_path(effect_id, theme)),
            # FX3: undo/redo state survives a server restart on disk
            "history": fx_history.state(self, effect_id, theme),
        }

    def _before_state(self, effect_id, theme):
        """Current working spec (what an edit would replace), or None."""
        wpath = self.working_path(effect_id, theme)
        if not wpath.is_file():
            return None
        try:
            return fx_spec.load_spec(wpath)
        except (fx_spec.FxSpecError, OSError):
            return None

    # -- operations ----------------------------------------------------
    def list_effects(self, theme=None) -> dict:
        """Every effect of the theme: shipped specs plus working copies."""
        theme = check_theme(theme or self.settings()["theme"])
        fx_dir = self.theme_fx_dir(theme)
        effects: dict[str, dict] = {}
        if fx_dir.is_dir():
            for p in sorted(fx_dir.glob("*.json")):
                if p.name in RESERVED_FX_FILES:
                    continue
                eff_id = p.stem
                entry = {"id": eff_id, "name": eff_id, "seed": False,
                         "shipped": True, "has_working": False,
                         "path": str(p)}
                try:
                    spec = fx_spec.load_spec(p)
                    entry["name"] = spec.get("name") or eff_id
                    entry["seed"] = bool(spec.get("seed"))
                except (fx_spec.FxSpecError, OSError):
                    entry["parse_error"] = True
                effects[eff_id] = entry
        work_theme = self.work_root / theme
        if work_theme.is_dir():
            for d in sorted(work_theme.iterdir()):
                if not d.is_dir():
                    continue
                wpath = d / "working.json"
                if not wpath.is_file():
                    continue
                eff_id = d.name
                entry = effects.get(eff_id)
                if entry is None:
                    entry = {"id": eff_id, "name": eff_id, "seed": False,
                             "shipped": False, "has_working": False,
                             "path": None}
                    effects[eff_id] = entry
                entry["has_working"] = True
                try:
                    spec = fx_spec.load_spec(wpath)
                    entry["name"] = spec.get("name") or eff_id
                except (fx_spec.FxSpecError, OSError):
                    pass
        return {"theme": theme,
                "effects": sorted(effects.values(),
                                  key=lambda e: e["id"])}

    def open_effect(self, effect_id, theme=None) -> dict:
        """Open an effect into fx_work; first open also snapshots it."""
        effect_id = check_effect_id(effect_id)
        theme = check_theme(theme or self.settings()["theme"])
        wdir = self.work_dir(effect_id, theme)
        wpath = wdir / "working.json"
        if not wpath.is_file():
            spath = self.shipped_path(effect_id, theme)
            if not spath.is_file():
                raise KeyError(effect_id)
            wdir.mkdir(parents=True, exist_ok=True)
            first_open = wdir / "first_open.json"
            if not first_open.exists():
                shutil.copyfile(spath, first_open)
            fx_spec.write_text_atomic(
                wpath, spath.read_text(encoding="utf-8"))
            (wdir / "art").mkdir(exist_ok=True)
        spec = fx_spec.load_spec(wpath)
        return self._open_result(effect_id, spec, theme)

    def create_effect(self, effect_id, theme=None, name=None) -> dict:
        """New effect from the empty template, as a working copy."""
        effect_id = check_effect_id(effect_id)
        theme = check_theme(theme or self.settings()["theme"])
        if self.shipped_path(effect_id, theme).is_file():
            raise FxStoreError(f"effect '{effect_id}' already exists (shipped)")
        if self.working_path(effect_id, theme).is_file():
            raise FxStoreError(f"effect '{effect_id}' already exists (working)")
        spec = fx_spec.empty_template(effect_id, name)
        wdir = self.work_dir(effect_id, theme)
        wdir.mkdir(parents=True, exist_ok=True)
        (wdir / "art").mkdir(exist_ok=True)
        fx_spec.save_spec(spec, self.working_path(effect_id, theme))
        return self._open_result(effect_id, spec, theme)

    def duplicate_effect(self, source_id, new_id, theme=None) -> dict:
        """Copy an effect (working or shipped) under a fresh id."""
        source_id = check_effect_id(source_id)
        new_id = check_effect_id(new_id)
        theme = check_theme(theme or self.settings()["theme"])
        spec = self._load_any(source_id, theme)
        if self.shipped_path(new_id, theme).is_file():
            raise FxStoreError(f"effect '{new_id}' already exists (shipped)")
        if self.working_path(new_id, theme).is_file():
            raise FxStoreError(f"effect '{new_id}' already exists (working)")
        spec = dict(spec)
        spec["id"] = new_id
        wdir = self.work_dir(new_id, theme)
        wdir.mkdir(parents=True, exist_ok=True)
        (wdir / "art").mkdir(exist_ok=True)
        fx_spec.save_spec(spec, self.working_path(new_id, theme))
        return self._open_result(new_id, spec, theme)

    def reset_effect(self, effect_id, theme=None) -> dict:
        """Back to the seed copy in fx/seeds/, else the first-opened file."""
        effect_id = check_effect_id(effect_id)
        theme = check_theme(theme or self.settings()["theme"])
        seed_path = self.seeds_dir(theme) / f"{effect_id}.json"
        if seed_path.is_file():
            text = seed_path.read_text(encoding="utf-8")
            origin = "seed"
        else:
            first_open = self.work_dir(effect_id, theme) / "first_open.json"
            if first_open.is_file():
                text = first_open.read_text(encoding="utf-8")
                origin = "first_open"
            else:
                raise FxStoreError(
                    f"no seed copy for effect '{effect_id}' "
                    "(nothing to reset to)")
        wdir = self.work_dir(effect_id, theme)
        wdir.mkdir(parents=True, exist_ok=True)
        before = self._before_state(effect_id, theme)
        if before is not None:
            fx_history.record(self, effect_id, theme, before, "reset to seed")
        fx_spec.write_text_atomic(self.working_path(effect_id, theme), text)
        spec = fx_spec.load_spec(self.working_path(effect_id, theme))
        fx_preview.note_write(self, effect_id, theme)
        result = self._open_result(effect_id, spec, theme)
        result["reset_origin"] = origin
        return result

    def save_effect(self, effect_id, spec, theme=None) -> dict:
        """Validate then save working.json atomically; errors block saving."""
        effect_id = check_effect_id(effect_id)
        theme = check_theme(theme or self.settings()["theme"])
        if not isinstance(spec, dict):
            raise FxStoreError("spec must be a JSON object")
        spec_id = spec.get("id")
        if spec_id is not None and str(spec_id) != effect_id:
            raise FxStoreError(
                f"spec id '{spec_id}' does not match effect id '{effect_id}'")
        validation = fx_spec.validate_spec(spec, self._known_art_ids(theme))
        if not validation["valid"]:
            fx_preview.note_error(self, effect_id, theme, validation["errors"])
            return {"ok": False, "saved": False, "id": effect_id,
                    "theme": theme, "errors": validation["errors"],
                    "warnings": validation["warnings"]}
        wdir = self.work_dir(effect_id, theme)
        wdir.mkdir(parents=True, exist_ok=True)
        before = self._before_state(effect_id, theme)
        fx_spec.save_spec(spec, self.working_path(effect_id, theme))
        if before is not None:
            fx_history.record(self, effect_id, theme, before, "save spec")
        fx_preview.note_write(self, effect_id, theme)
        result = {"ok": True, "saved": True, "id": effect_id, "theme": theme,
                  "errors": [], "warnings": validation["warnings"],
                  "working_path": str(self.working_path(effect_id, theme))}
        result["history"] = fx_history.state(self, effect_id, theme)
        return result