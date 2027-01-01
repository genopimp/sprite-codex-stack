# -*- coding: utf-8 -*-
"""FX7: export a tuned effect into the game's theme fx pack.

Export writes, for the chosen theme only:
  data/themes/<theme>/fx/<effect_id>.json      the validated spec
  data/themes/<theme>/fx/art/<art_id>.png      the PNGs the spec uses
  data/themes/<theme>/fx/manifest.json         art id -> file name (the flat
                                               shape FxLibrary reads)
  data/themes/<theme>/fx/bindings.json         only through the binding routes

It never writes fx/seeds/, never commits anything and never touches a file
outside the theme's fx folder. Every replaced file is copied to a backup
under fx_work/backups/<timestamp>/<theme>/ before it is overwritten. Specs
are validated before a single byte is written: an invalid effect refuses the
whole export.
"""
from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path

import fx_canvas
import fx_spec
import fx_store
import fx_versions

MANIFEST_NAME = "manifest.json"
BINDINGS_NAME = "bindings.json"
ART_SUBDIR = "art"
SEEDS_SUBDIR = "seeds"
BINDING_KINDS = ("power", "weapon", "damage_type")
# file names in the fx folder that are not effect specs - never export over
RESERVED_IDS = frozenset({"manifest", "bindings", "seeds", "art"})
# the game's neutral list of ranged sources (M41), read-only from here
RANGED_SOURCES_REL = Path("data") / "fx_ranged_sources.json"
BACKUP_DIR_NAME = "backups"
_MISSING = object()


class FxExportError(Exception):
    """User-facing export error (refused write, bad binding, ...)."""


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _rel(fx_dir: Path, target: Path) -> str:
    try:
        return Path(target).relative_to(fx_dir).as_posix()
    except ValueError:
        return Path(target).name


def read_json_obj(path) -> dict:
    """A JSON object from disk; {} when missing, unreadable or not an object."""
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path, obj) -> None:
    fx_spec.write_text_atomic(path,
                              json.dumps(obj, ensure_ascii=False, indent=2)
                              + "\n")


# ------------------------------------------------------------------ targets
def spec_target(store, effect_id, theme=None) -> Path:
    return store.shipped_path(effect_id, theme)


def art_target(store, art_id, theme=None) -> Path:
    art_id = fx_canvas._check_art_id(art_id)
    if not art_id:
        raise FxExportError(f"invalid art id '{art_id}'")
    return store.theme_fx_dir(theme) / ART_SUBDIR / f"{art_id}.png"


def manifest_target(store, theme=None) -> Path:
    return store.manifest_path(theme)


def bindings_target(store, theme=None) -> Path:
    return store.theme_fx_dir(theme) / BINDINGS_NAME


def backup_root(store) -> Path:
    """Backups of replaced files live next to fx_work, never in the repo."""
    return Path(store.work_root) / BACKUP_DIR_NAME


def backup_path(store, target, theme=None, stamp=None) -> Path:
    """Where one replaced file is copied before it gets overwritten."""
    fx_dir = Path(store.theme_fx_dir(theme))
    return (backup_root(store) / (stamp or _stamp())
            / fx_store.check_theme(theme) / _rel(fx_dir, target))


def _assert_inside_fx(fx_dir, target) -> Path:
    """Refuse any write outside the theme fx folder or into fx/seeds/."""
    fx_dir = Path(fx_dir).resolve()
    p = Path(target).resolve()
    if fx_dir not in p.parents:
        raise FxExportError(
            f"refusing to write outside the theme fx folder: {p}")
    if fx_dir / SEEDS_SUBDIR in p.parents:
        raise FxExportError(f"refusing to write into fx/{SEEDS_SUBDIR}/: {p}")
    return p
    return p


# ------------------------------------------------------- manifest / bindings
def manifest_entry_for(art_id) -> str:
    """The manifest value for one art id: its file name under fx/art."""
    return f"{fx_canvas._check_art_id(art_id)}.png"


def load_manifest(store, theme=None) -> dict:
    """The theme manifest verbatim; unknown keys (comment) survive."""
    return read_json_obj(manifest_target(store, theme))


def load_bindings(store, theme=None) -> dict:
    """bindings.json as the three maps power / weapon / damage_type."""
    raw = read_json_obj(bindings_target(store, theme))
    out = {}
    for kind in BINDING_KINDS:
        section = raw.get(kind)
        out[kind] = ({str(k): v for k, v in section.items()}
                     if isinstance(section, dict) else {})
    return out


def load_ranged_sources(store, theme=None) -> list:
    """The game's neutral ranged source list ([] when the game has none)."""
    repo = Path(store.settings()["game_repo"])
    data = read_json_obj(repo / RANGED_SOURCES_REL)
    out = []
    for src in data.get("sources") or []:
        if not isinstance(src, dict):
            continue
        kind = str(src.get("kind") or "").strip()
        sid = str(src.get("id") or "").strip()
        if kind and sid:
            out.append({"kind": kind, "id": sid,
                        "damage_type": src.get("damage_type")})
    return out


def check_binding_rule(bindings: dict, sources: list) -> list:
    """The M41 rule applied to a prospective bindings map.

    Every listed ranged source must keep a binding, and no two ranged sources
    may share one effect id. Returns the messages; empty means allowed.
    """
    errors: list = []
    used: dict = {}
    for src in sources:
        kind, sid = src["kind"], src["id"]
        section = bindings.get(kind)
        effect = section.get(sid) if isinstance(section, dict) else None
        effect = str(effect).strip() if isinstance(effect, str) else ""
        if not effect:
            errors.append(
                f"the ranged source '{kind}.{sid}' would have no effect")
            continue
        owner = used.get(effect)
        if owner is not None:
            errors.append(
                f"the ranged sources '{owner}' and '{kind}.{sid}' would "
                f"share the effect '{effect}'")
        else:
            used[effect] = f"{kind}.{sid}"
    return errors


def bindings_view(store, theme=None) -> dict:
    """The theme's bindings plus the ranged-source coverage report."""
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    bindings = load_bindings(store, theme)
    sources = load_ranged_sources(store)
    unbound: list = []
    shared: list = []
    missing: list = []
    seen: dict = {}
    for src in sources:
        key = f"{src['kind']}.{src['id']}"
        effect = (bindings.get(src["kind"]) or {}).get(src["id"])
        effect = str(effect).strip() if isinstance(effect, str) else ""
        if not effect:
            unbound.append(key)
            continue
        if effect in seen:
            shared.append({"effect": effect, "sources": [seen[effect], key]})
        else:
            seen[effect] = key
        if not (store.working_path(effect, theme).is_file()
                or store.shipped_path(effect, theme).is_file()):
            missing.append({"source": key, "effect": effect})
    return {"ok": True, "theme": theme,
            "path": str(bindings_target(store, theme)),
            "bindings": bindings, "sources": sources,
            "unbound_sources": unbound, "shared_effects": shared,
            "missing_effects": missing,
            "rule_errors": check_binding_rule(bindings, sources)}


def _check_kind(kind) -> str:
    kind = str(kind or "").strip().lower()
    if kind not in BINDING_KINDS:
        raise FxExportError(
            f"invalid binding kind '{kind}' (expected one of: "
            f"{', '.join(BINDING_KINDS)})")
    return kind


def _check_source(source) -> str:
    source = str(source or "").strip()
    if not source or len(source) > 64 or "/" in source or "\\" in source \
            or ".." in source:
        raise FxExportError(f"invalid source id '{source}'")
    return source
    return source


# ------------------------------------------------------------------ planning
def _check_id_list(ids):
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, (list, tuple)):
        raise FxExportError("ids must be a list of effect ids")
    return [fx_store.check_effect_id(i) for i in ids]


def resolve_ids(store, ids=None, theme=None, all_effects=False) -> list:
    """The effects to export: an explicit list, all, or the working copies."""
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    if all_effects:
        picked = [e["id"] for e in store.list_effects(theme=theme)["effects"]]
    elif ids is not None:
        picked = _check_id_list(ids)
    else:
        picked = [e["id"] for e in store.list_effects(theme=theme)["effects"]
                  if e.get("has_working")]
        if not picked:
            raise FxExportError(
                "nothing to export: no working copies, pick effects or "
                "export all")
    out: list = []
    for effect_id in picked:
        if effect_id in RESERVED_IDS:
            raise FxExportError(
                f"refusing to write the reserved fx file '{effect_id}'")
        if effect_id not in out:
            out.append(effect_id)
    if not out:
        raise FxExportError("no effects to export")
    return out


def _load_for_export(store, effect_id, theme):
    """The working copy when there is one, else the shipped file."""
    wpath = store.working_path(effect_id, theme)
    if wpath.is_file():
        return fx_spec.load_spec(wpath), "working"
    spath = store.shipped_path(effect_id, theme)
    if not spath.is_file():
        raise KeyError(effect_id)
    return fx_spec.load_spec(spath), "shipped"


def _file_entry(kind, fx_dir, target, new_text, old_obj=_MISSING,
                new_obj=_MISSING, new_bytes=None) -> dict:
    """One planned file: where it goes, its status and its diff.

    Status 'same' only when the bytes on disk already equal what we would
    write; 'new' when the file does not exist yet; 'changed' otherwise.
    """
    target = Path(target)
    entry = {"kind": kind, "path": str(target),
             "rel": _rel(fx_dir, target), "status": "new"}
    if new_bytes is not None:
        entry["bytes"] = len(new_bytes)
    else:
        entry["bytes"] = len(new_text.encode("utf-8"))
    exists = target.is_file()
    old_text = None
    if exists:
        try:
            old_text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            old_text = None
        if new_bytes is None and old_text is not None \
                and old_text == new_text:
            entry["status"] = "same"
        elif entry["status"] != "same":
            entry["status"] = "changed"
    if old_obj is not _MISSING and new_obj is not _MISSING:
        changes = fx_versions.diff_json(old_obj, new_obj)
        entry["changes"] = changes
        entry["diff_lines"] = fx_versions.render_lines(changes)
        entry["equal"] = not changes
        entry["exists"] = exists
    return entry


def _art_entry(store, fx_dir, effect_id, art_id, theme) -> dict:
    """The planned PNG for one art id; status 'missing' when none exists."""
    src = fx_canvas.resolve_art_file(store, effect_id, art_id, theme)
    target = art_target(store, art_id, theme)
    _assert_inside_fx(fx_dir, target)
    info = {"kind": "art", "art_id": art_id, "path": str(target),
            "rel": _rel(fx_dir, target)}
    if src is None:
        info["status"] = "missing"
        info["source"] = None
        return info
    src = Path(src)
    data = src.read_bytes()
    info["source"] = str(src)
    info["bytes"] = len(data)
    info["status"] = "new"
    info["equal"] = False
    if target.is_file():
        try:
            same = target.read_bytes() == data
        except OSError:
            same = False
        info["status"] = "same" if same else "changed"
        info["equal"] = same
    return info


def plan_export(store, ids=None, theme=None, all_effects=False,
                binding=None) -> dict:
    """What an export would write: the files, their statuses and their diffs."""
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    fx_dir = store.theme_fx_dir(theme)
    effect_ids = resolve_ids(store, ids, theme=theme, all_effects=all_effects)
    manifest = load_manifest(store, theme)
    known_art = set(manifest.keys())

    files: list = []
    effects: list = []
    missing_art: list = []
    errors: list = []
    warnings: list = []
    manifest_updates: dict = {}

    for effect_id in effect_ids:
        spec, origin = _load_for_export(store, effect_id, theme)
        validation = fx_spec.validate_spec(spec, known_art)
        art_ids = fx_canvas.collect_art_ids(spec)
        spath = spec_target(store, effect_id, theme)
        entry = {"id": effect_id, "origin": origin, "target": str(spath),
                 "rel": _rel(fx_dir, spath),
                 "layers": len(spec.get("layers") or [])
                 if isinstance(spec.get("layers"), list) else 0,
                 "art": art_ids, "valid": validation["valid"],
                 "errors": validation["errors"],
                 "warnings": validation["warnings"]}
        effects.append(entry)
        errors.extend(f"{effect_id}: {e}" for e in validation["errors"])
        warnings.extend(f"{effect_id}: {w}" for w in validation["warnings"])
        if not validation["valid"]:
            continue
        try:
            _assert_inside_fx(fx_dir, spath)
        except FxExportError as exc:
            errors.append(f"{effect_id}: {exc}")
            continue
        old_obj = read_json_obj(spath) if spath.is_file() else _MISSING
        files.append(_file_entry("spec", fx_dir, spath,
                                 fx_spec.to_json(spec) + "\n",
                                 old_obj, spec) | {"effect_id": effect_id,
                                                   "origin": origin})
        for art_id in art_ids:
            info = _art_entry(store, fx_dir, effect_id, art_id, theme)
            files.append(info)
            if info["status"] == "missing":
                missing_art.append({"id": effect_id, "art_id": art_id})
                warnings.append(
                    f"{effect_id}: art id '{art_id}' has no PNG; the "
                    "procedural fallback will play")
            else:
                manifest_updates[art_id] = manifest_entry_for(art_id)

    # the manifest merge keeps every existing key and value, adds ours
    if manifest_updates:
        new_manifest = dict(manifest)
        new_manifest.update(manifest_updates)
        files.append(_file_entry("manifest", fx_dir,
                                 manifest_target(store, theme),
                                 json.dumps(new_manifest, ensure_ascii=False,
                                            indent=2) + "\n",
                                 manifest, new_manifest))

    if binding:
        kind = _check_kind(binding.get("kind"))
        source = _check_source(binding.get("source"))
        effect_id = fx_store.check_effect_id(binding.get("effect"))
        new_bindings = load_bindings(store, theme)
        new_bindings[kind][source] = effect_id
        rule = check_binding_rule(new_bindings, load_ranged_sources(store))
        errors.extend(rule)
        if not rule:
            files.append(_file_entry(
                "bindings", fx_dir, bindings_target(store, theme),
                json.dumps(new_bindings, indent=2) + "\n",
                read_json_obj(bindings_target(store, theme)), new_bindings))

    return {"ok": not errors, "theme": theme, "fx_dir": str(fx_dir),
            "effects": effects, "files": files, "errors": errors,
            "warnings": warnings, "missing_art": missing_art,
            "written": [f["rel"] for f in files
                        if f["status"] in ("new", "changed")],
            "unchanged": [f["rel"] for f in files if f["status"] == "same"]}


# ------------------------------------------------------------------ writing
def _backup_file(store, target, theme, stamp) -> str:
    """Copy a file that already exists aside before it is replaced."""
    target = Path(target)
    if not target.is_file():
        return ""
    dest = backup_path(store, target, theme, stamp)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(target), str(dest))
    return str(dest)


def export(store, ids=None, theme=None, all_effects=False, backup=True,
           stamp=None) -> dict:
    """Validate, back up and write the planned files into the theme fx pack.

    An invalid spec refuses the whole export: nothing is written and the
    validation errors come back with the plan.
    """
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    plan = plan_export(store, ids=ids, theme=theme, all_effects=all_effects)
    result = {"ok": plan["ok"], "exported": False, "dry_run": False,
              "theme": theme, "fx_dir": plan["fx_dir"],
              "effects": [e["id"] for e in plan["effects"]],
              "files": plan["files"], "errors": list(plan["errors"]),
              "warnings": plan["warnings"],
              "missing_art": plan["missing_art"],
              "written": [], "unchanged": list(plan["unchanged"]),
              "backups": [], "stamp": stamp or _stamp()}
    if not plan["ok"]:
        result["reason"] = "invalid spec"
        return result

    written: list = []
    backups: list = []
    for f in plan["files"]:
        kind = f["kind"]
        if kind == "manifest":
            continue  # written once, after the art
        if f.get("status") == "missing":
            continue  # no PNG anywhere: nothing to write for this slot
        if kind == "art" and not f.get("source"):
            continue
        if f.get("status") == "same":
            # the bytes on disk already match: leave the file alone
            f["written"] = False
            continue
        target = Path(f["path"])
        try:
            _assert_inside_fx(plan["fx_dir"], target)
            if backup:
                saved = _backup_file(store, target, theme, result["stamp"])
                if saved:
                    backups.append(saved)
                    f["backup"] = saved
            if kind == "spec":
                spec = _load_for_export(store, f["effect_id"], theme)[0]
                fx_spec.save_spec(spec, target)
            elif kind == "art":
                data = Path(f["source"]).read_bytes()
                fx_spec.write_bytes_atomic(target, data)
        except (OSError, fx_spec.FxSpecError) as exc:
            result["errors"].append(f"{f['rel']}: {exc}")
            result["ok"] = False
            continue
        f["written"] = True
        written.append(f["rel"])

    # the manifest merge: existing entries and keys stay, ours are added
    planned = [f for f in plan["files"]
               if f["kind"] == "art" and f["status"] != "missing"]
    if planned:
        target = manifest_target(store, theme)
        current = load_manifest(store, theme)
        merged = dict(current)
        merged.update({f["art_id"]: manifest_entry_for(f["art_id"])
                       for f in planned})
        if merged != current:
            try:
                if backup:
                    saved = _backup_file(store, target, theme, result["stamp"])
                    if saved:
                        backups.append(saved)
                _write_json(target, merged)
                written.append(MANIFEST_NAME)
                result["manifest_written"] = True
            except OSError as exc:
                result["errors"].append(f"{MANIFEST_NAME}: {exc}")
                result["ok"] = False
        for f in plan["files"]:
            if f["kind"] == "manifest":
                f["status"] = "changed" if merged != current else "same"
                f["written"] = merged != current
    result["written"] = written
    result["backups"] = backups
    result["exported"] = result["ok"] and bool(written)
    result["manifest"] = str(manifest_target(store, theme))
    return result


# ------------------------------------------------------------------ bindings
def _mutate_bindings(store, kind, source, effect, theme):
    """bindings.json with one entry changed, unknown keys preserved."""
    raw = read_json_obj(bindings_target(store, theme))
    out = dict(raw)
    section = raw.get(kind)
    section = dict(section) if isinstance(section, dict) else {}
    if effect is None:
        section.pop(source, None)
    else:
        section[source] = effect
    out[kind] = section
    for key in BINDING_KINDS:
        out.setdefault(key, {})
    view = {k: (out.get(k) if isinstance(out.get(k), dict) else {})
            for k in BINDING_KINDS}
    return out, view


def _bind_result(store, theme, kind, source, effect, new_raw, view,
                 dry_run) -> dict:
    rule = check_binding_rule(view, load_ranged_sources(store))
    out = {"ok": not rule, "theme": theme, "kind": kind, "source": source,
           "effect": effect, "path": str(bindings_target(store, theme)),
           "bindings": view, "errors": rule, "dry_run": bool(dry_run),
           "written": False, "backup": None}
    if rule or dry_run:
        return out
    stamp = _stamp()
    target = bindings_target(store, theme)
    _assert_inside_fx(store.theme_fx_dir(theme), target)
    if target.is_file():
        out["backup"] = _backup_file(store, target, theme, stamp)
    _write_json(target, new_raw)
    out["written"] = True
    return out


def set_binding(store, kind=None, source=None, effect=None, theme=None,
                dry_run=False) -> dict:
    """Point one power, weapon or damage type at an effect.

    Refused when the change would leave a listed ranged source without an
    effect or make two ranged sources share one (the game's M41 rule).
    """
    kind = _check_kind(kind)
    source = _check_source(source)
    effect = fx_store.check_effect_id(effect)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    if not (store.working_path(effect, theme).is_file()
            or store.shipped_path(effect, theme).is_file()):
        raise KeyError(effect)
    new_raw, view = _mutate_bindings(store, kind, source, effect, theme)
    return _bind_result(store, theme, kind, source, effect, new_raw, view,
                        dry_run)


def clear_binding(store, kind=None, source=None, theme=None,
                  dry_run=False) -> dict:
    """Drop one binding; refused when a ranged source would lose its effect."""
    kind = _check_kind(kind)
    source = _check_source(source)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    new_raw, view = _mutate_bindings(store, kind, source, None, theme)
    return _bind_result(store, theme, kind, source, None, new_raw, view,
                        dry_run)
