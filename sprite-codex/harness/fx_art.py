# -*- coding: utf-8 -*-
"""FX6: art pieces for effects - slots, assignment and existing assets.

Every art id a layer references is an art slot. A slot is filled by
generating a still (fx_artgen), uploading a PNG, or picking an existing
asset from the game's assets folder, the theme fx pack, earlier runs or
the harness uploads folder. The chosen PNG is copied into the working art
folder as <art_id>.png and its prompt is recorded in <art_id>.json next
to it, so the still can always be regenerated. Nothing here ever writes
into the game repo.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import fx_canvas
import fx_preview
import fx_spec
import fx_store

HARNESS_DIR = Path(__file__).resolve().parent
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_ASSET_BYTES = 20 * 1024 * 1024  # 20 MiB
# sources scanned by art_assets, in listing order; each is (label, folder)
SOURCE_LABELS = ("assets", "theme_art", "runs", "uploads")


class FxArtError(Exception):
    """User-facing art error (bad slot, missing file, ...)."""


def check_art_id(art_id) -> str:
    art_id = fx_canvas._check_art_id(art_id)
    if not art_id:
        raise FxArtError(f"invalid art id '{art_id}'")
    return art_id


# ------------------------------------------------------------------ meta file
def meta_path(store, effect_id, art_id, theme=None) -> Path:
    art_id = check_art_id(art_id)
    return store.work_dir(effect_id, theme) / "art" / f"{art_id}.json"


def read_meta(store, effect_id, art_id, theme=None) -> dict:
    p = meta_path(store, effect_id, art_id, theme)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def write_meta(store, effect_id, art_id, theme=None, **updates) -> dict:
    """Merge updates into the slot's meta file (records the prompt so the
    still can be regenerated) and save it atomically."""
    art_id = check_art_id(art_id)
    meta = read_meta(store, effect_id, art_id, theme)
    meta.update({k: v for k, v in updates.items() if v is not None})
    meta["art_id"] = art_id
    meta["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    fx_spec.write_text_atomic(meta_path(store, effect_id, art_id, theme),
                              json.dumps(meta, ensure_ascii=False, indent=2)
                              + "\n")
    return meta


# ------------------------------------------------------------------ slots
def _load_spec(store, effect_id, theme):
    wpath = store.working_path(effect_id, theme)
    if wpath.is_file():
        return fx_spec.load_spec(wpath)
    spath = store.shipped_path(effect_id, theme)
    if not spath.is_file():
        raise KeyError(effect_id)
    return fx_spec.load_spec(spath)


def slots(store, effect_id, theme=None) -> dict:
    """Every art slot the open effect's layers reference, with its state."""
    effect_id = fx_store.check_effect_id(effect_id)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    spec = _load_spec(store, effect_id, theme)
    out = []
    for art_id in fx_canvas.collect_art_ids(spec):
        working_png = store.work_dir(effect_id, theme) / "art" / f"{art_id}.png"
        resolved = fx_canvas.resolve_art_file(store, effect_id, art_id, theme)
        meta = read_meta(store, effect_id, art_id, theme)
        out.append({
            "art_id": art_id,
            "assigned": resolved is not None,
            "source": ("working" if working_png.is_file()
                       else "theme" if resolved is not None else None),
            "url": (fx_canvas.art_url(effect_id, art_id, theme)
                    if resolved else None),
            "path": str(resolved) if resolved else None,
            "prompt": meta.get("prompt"),
            "generator": meta.get("generator"),
            "seed": meta.get("seed"),
            "qa": meta.get("qa"),
            "attempts": meta.get("attempts") or [],
            "chosen_by": meta.get("chosen_by"),
        })
    return {"ok": True, "id": effect_id, "theme": theme, "slots": out}


# ------------------------------------------------------- existing assets
def asset_sources(store, theme=None) -> dict:
    """Folder scanned per source label (game repo and harness only)."""
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    game_repo = Path(store.settings()["game_repo"])
    return {
        "assets": game_repo / "assets",
        "theme_art": store.theme_fx_dir(theme) / "art",
        "runs": HARNESS_DIR / "runs",
        "uploads": HARNESS_DIR / "uploads",
    }


def list_assets(store, theme=None) -> dict:
    """Every PNG the user can pick from, as source/relative refs."""
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    sources = asset_sources(store, theme)
    out = []
    for source, folder in sources.items():
        folder = Path(folder)
        if not folder.is_dir():
            continue
        for p in sorted(folder.rglob("*.png")):
            if not p.is_file():
                continue
            try:
                rel = p.relative_to(folder).as_posix()
                stat = p.stat()
            except (ValueError, OSError):
                continue
            out.append({"source": source, "rel": rel,
                        "ref": f"{source}/{rel}", "name": p.name,
                        "path": str(p), "size": stat.st_size,
                        "mtime": int(stat.st_mtime)})
    out.sort(key=lambda a: (a["source"], a["rel"]))
    return {"ok": True, "theme": theme, "assets": out,
            "sources": {k: str(v) for k, v in sources.items()}}


def resolve_asset_ref(store, ref, theme=None) -> Path:
    """Map an art_assets ref back to its PNG, refusing escapes."""
    ref = str(ref or "").strip().replace("\\", "/")
    source, _, rel = ref.partition("/")
    if source not in SOURCE_LABELS or not rel or rel.startswith("/") \
            or ".." in rel.split("/"):
        raise FxArtError(f"unknown asset ref '{ref}'")
    folder = Path(asset_sources(store, theme)[source])
    p = folder.joinpath(*rel.split("/"))
    try:
        p = p.resolve()
        base = folder.resolve()
        if base not in p.parents or p.suffix.lower() != ".png" \
                or not p.is_file():
            raise FxArtError(f"unknown asset ref '{ref}'")
        return p
    except FxArtError:
        raise
    except OSError as exc:
        raise FxArtError(f"unknown asset ref '{ref}' ({exc})")
# ------------------------------------------------------------- assignment
def assign_art(store, effect_id, art_id, theme=None, src_path=None,
               data=None, prompt=None, generator=None, seed=None,
               chosen_by="assigned", source_path=None, qa=None,
               attempts=None, note_write=True) -> dict:
    """Copy a PNG into the working art folder and record its meta.

    `src_path` is an absolute server-side path (an uploaded file counts:
    /api/upload returns one); `data` is raw PNG bytes for generated
    stills. The prompt is kept in the meta so regeneration can reuse it.
    """
    effect_id = fx_store.check_effect_id(effect_id)
    art_id = check_art_id(art_id)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    if data is None:
        if not src_path:
            raise FxArtError("no PNG source given (path or bytes)")
        src = Path(str(src_path))
        if not src.is_absolute():
            raise FxArtError(f"asset path must be absolute: '{src_path}'")
        src = src.resolve()
        if not src.is_file():
            raise FxArtError(f"file not found: {src}")
        if src.suffix.lower() != ".png":
            raise FxArtError(f"not a PNG: {src.name}")
        data = src.read_bytes()
        source_path = str(src)
    if not data.startswith(PNG_MAGIC):
        raise FxArtError("not a PNG file (bad magic)")
    if len(data) > MAX_ASSET_BYTES:
        raise FxArtError("PNG larger than 20 MiB")
    dest_dir = store.work_dir(effect_id, theme) / "art"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{art_id}.png"
    fx_spec.write_bytes_atomic(dest, data)
    meta = write_meta(store, effect_id, art_id, theme,
                      prompt=prompt, generator=generator, seed=seed,
                      chosen_by=chosen_by, source_path=source_path,
                      qa=qa, attempts=attempts)
    if note_write:
        # FX4 contract: an art change touches the art folder so the Godot
        # preview reloads within about a second.
        fx_preview.note_write(store, effect_id, theme)
    return {"ok": True, "id": effect_id, "theme": theme, "art_id": art_id,
            "path": str(dest), "url": fx_canvas.art_url(effect_id, art_id,
                                                        theme),
            "meta": meta}


def assign_from_ref(store, effect_id, art_id, ref, theme=None,
                    prompt=None) -> dict:
    """Pick an existing asset (by art_assets ref) into the working art."""
    src = resolve_asset_ref(store, ref, theme)
    return assign_art(store, effect_id, art_id, theme, src_path=src,
                      prompt=prompt, chosen_by="picked",
                      source_path=str(src))


def clear_art(store, effect_id, art_id, theme=None) -> dict:
    """Remove the working PNG and meta for one slot (theme art untouched)."""
    effect_id = fx_store.check_effect_id(effect_id)
    art_id = check_art_id(art_id)
    theme = fx_store.check_theme(theme or store.settings()["theme"])
    art_dir = store.work_dir(effect_id, theme) / "art"
    removed = []
    for p in (art_dir / f"{art_id}.png",
              meta_path(store, effect_id, art_id, theme)):
        if p.is_file():
            p.unlink()
            removed.append(str(p))
    if removed:
        fx_preview.note_write(store, effect_id, theme)
    return {"ok": True, "id": effect_id, "art_id": art_id,
            "removed": removed}