# -*- coding: utf-8 -*-
"""Concepts store for the Sprite-Codex harness.

Structured sprite specs (description, colors, materials, silhouette/pose,
features/parts, props/motifs) plus generator-optimized prompts
(sdxl_prompt, flux_prompt). Persisted as JSON in harness/concepts.json with
atomic writes. stdlib only.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import parser as desc_parser
import prompts
import runner

HARNESS_DIR = Path(__file__).resolve().parent
CONCEPTS_PATH = Path(os.environ.get("CONCEPTS_PATH") or (HARNESS_DIR / "concepts.json"))
EXPORT_DIR = HARNESS_DIR.parent

CONCEPT_CATEGORIES = ("character", "item", "prop", "enemy", "archetype")
SPEC_KEYS = ("description", "colors", "materials", "silhouette_pose",
             "features_parts", "props_motifs")
TEXT_KEYS = ("name", "category", "slot", "description", "materials",
             "silhouette_pose", "features_parts", "props_motifs",
             "sdxl_prompt", "flux_prompt", "guidance")

_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _flat(v) -> str:
    return prompts._flat(v)


def slugify(text: str) -> str:
    t = re.sub(r"[^a-z0-9-]+", "_", str(text or "").lower()).strip("_-")
    return t[:64] or "concept"


def render_category(concept: dict) -> str:
    """Map a concept category onto a baker-valid category."""
    raw = str(concept.get("category") or "").strip().lower()
    if raw in desc_parser.VALID_CATEGORIES:
        return raw
    if raw in ("character", "enemy", "archetype", "creature", "npc"):
        return "class"
    if raw in ("item", "prop", "object"):
        return "item"
    return desc_parser.map_category(
        raw, text=f"{concept.get('name', '')} {concept.get('description', '')}")


def normalize_colors(colors):
    if isinstance(colors, dict):
        return {str(k): _flat(v) for k, v in colors.items() if _flat(v)}
    if isinstance(colors, (list, tuple)):
        vals = [_flat(c) for c in colors if _flat(c)]
        keys = ("primary", "secondary", "accent")
        return {keys[i] if i < 3 else f"color_{i + 1}": v for i, v in enumerate(vals)}
    return _flat(colors)


def _colors_from_source(raw: dict):
    if raw.get("colors"):
        return normalize_colors(raw.get("colors"))
    if raw.get("palette"):
        return normalize_colors(raw.get("palette"))
    return ""


class ConceptStore:
    def __init__(self, path=None, export_dir=None):
        self.path = Path(path) if path else CONCEPTS_PATH
        self.export_dir = Path(export_dir) if export_dir else self.path.parent.parent

    # -- persistence -----------------------------------------------------
    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, list):
            data = {"concepts": data}
        if not isinstance(data, dict):
            data = {}
        items = data.get("concepts")
        if not isinstance(items, list):
            items = []
        data["concepts"] = [c for c in items if isinstance(c, dict) and c.get("id")]
        return data

    def _save(self, data: dict) -> None:
        data["updated_at"] = _now()
        runner.write_json_atomic(self.path, data)

    # -- CRUD ------------------------------------------------------------
    def list_concepts(self) -> list:
        with _LOCK:
            return [dict(c) for c in self._load()["concepts"]]

    def get(self, cid: str):
        cid = str(cid or "")
        for c in self.list_concepts():
            if c.get("id") == cid:
                return c
        return None

    def _unique_id(self, base: str, existing: set) -> str:
        base = slugify(base)
        cand, n = base, 2
        while cand in existing:
            cand = f"{base}_{n}"
            n += 1
        return cand

    def _clean(self, data: dict, prev: dict | None = None) -> dict:
        out = dict(prev or {})
        for k in TEXT_KEYS:
            if k in data:
                v = data[k]
                out[k] = v if isinstance(v, (list, dict)) and k not in ("name", "category", "slot") else _flat(v)
        if "colors" in data:
            out["colors"] = normalize_colors(data["colors"])
        for k in ("from_instance_id", "from_short_id", "from_base_id", "qa_summary",
                  "source", "prompt_preoptimized"):
            if k in data:
                out[k] = data[k]
        if not out.get("name"):
            out["name"] = str(out.get("id") or "concept").replace("_", " ").title()
        if not out.get("category"):
            out["category"] = "character"
        if not out.get("slot"):
            out["slot"] = out["category"]
        for k in SPEC_KEYS:
            out.setdefault(k, "" if k != "colors" else "")
        out.setdefault("sdxl_prompt", "")
        out.setdefault("flux_prompt", "")
        out["render_category"] = render_category(out)
        out["updated_at"] = _now()
        return out

    def upsert_concept(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("concept must be an object")
        with _LOCK:
            store = self._load()
            items = store["concepts"]
            ids = {c["id"] for c in items}
            cid = slugify(data.get("id")) if str(data.get("id") or "").strip() else ""
            idx = next((i for i, c in enumerate(items) if c["id"] == cid), None) if cid else None
            if idx is None:
                if not cid:
                    cid = self._unique_id(data.get("name") or data.get("description") or "concept", ids)
                concept = self._clean(data)
                concept["id"] = cid
                concept["created_at"] = _now()
                concept.setdefault("source", "manual")
                items.append(concept)
            else:
                concept = self._clean(data, items[idx])
                concept["id"] = cid
                items[idx] = concept
            self._save(store)
            return dict(concept)

    def add_new(self, data: dict, base_id: str) -> dict:
        """Insert as a NEW concept with a unique id derived from base_id."""
        with _LOCK:
            store = self._load()
            ids = {c["id"] for c in store["concepts"]}
            cid = self._unique_id(base_id, ids)
            concept = self._clean(data)
            concept["id"] = cid
            concept["created_at"] = _now()
            store["concepts"].append(concept)
            self._save(store)
            return dict(concept)

    def delete_concept(self, cid: str) -> bool:
        with _LOCK:
            store = self._load()
            before = len(store["concepts"])
            store["concepts"] = [c for c in store["concepts"] if c["id"] != str(cid)]
            if len(store["concepts"]) == before:
                return False
            self._save(store)
            return True

    def clear_all(self) -> int:
        """Remove every saved concept. Returns how many were cleared."""
        with _LOCK:
            store = self._load()
            count = len(store["concepts"])
            store["concepts"] = []
            self._save(store)
            return count

    def select(self, ids=None) -> list:
        items = self.list_concepts()
        if ids is None:
            return items
        if isinstance(ids, str):
            ids = [ids]
        want = [str(i) for i in ids]
        by_id = {c["id"]: c for c in items}
        missing = [i for i in want if i not in by_id]
        if missing:
            raise KeyError("unknown concept id(s): " + ", ".join(missing))
        return [by_id[i] for i in want]

    # -- import / export -------------------------------------------------
    def import_from_file(self, path, overwrite: bool = False) -> dict:
        raw = desc_parser.parse_file(path)
        if not raw:
            raise ValueError(f"no sprite descriptions found in {path}")
        entries = desc_parser.normalize_all(raw)
        added, updated, skipped = [], [], []
        with _LOCK:
            store = self._load()
            by_id = {c["id"]: i for i, c in enumerate(store["concepts"])}
            for e in entries:
                cid = slugify(e["id"])
                data = {
                    "name": e.get("name") or cid,
                    "category": e.get("category"),
                    "slot": e.get("slot"),
                    "description": e.get("description") or "",
                    "colors": _colors_from_source(e),
                    "materials": _flat(e.get("materials")),
                    "silhouette_pose": _flat(e.get("silhouette_pose") or e.get("anatomy_and_silhouette")),
                    "features_parts": _flat(e.get("features_parts")),
                    "props_motifs": _flat(e.get("props_motifs") or e.get("gear_and_progression_hook")),
                    "sdxl_prompt": e.get("sdxl_prompt") or "",
                    "flux_prompt": _flat(e.get("flux_prompt")),
                    "source": f"import:{Path(path).name}",
                }
                if e.get("hook") and e.get("hook") != data["description"]:
                    data["hook"] = e.get("hook")
                if cid in by_id:
                    if not overwrite:
                        skipped.append(cid)
                        continue
                    c = self._clean(data, store["concepts"][by_id[cid]])
                    c["id"] = cid
                    store["concepts"][by_id[cid]] = c
                    updated.append(cid)
                else:
                    c = self._clean(data)
                    c["id"] = cid
                    c["created_at"] = _now()
                    store["concepts"].append(c)
                    by_id[cid] = len(store["concepts"]) - 1
                    added.append(cid)
            self._save(store)
        return {"added": added, "updated": updated, "skipped": skipped,
                "total": len(self.list_concepts())}

    def export_to_json(self, path=None, ids=None, filename: str | None = None) -> str:
        items = self.select(ids)
        if path is None:
            name = filename or f"concepts_export_{time.strftime('%Y%m%d_%H%M%S')}.json"
            name = Path(str(name)).name
            if not name.lower().endswith(".json"):
                name += ".json"
            path = self.export_dir / name
        path = Path(path)
        out = []
        for c in items:
            e = {
                "id": c["id"],
                "name": c.get("name"),
                "category": c.get("render_category") or render_category(c),
                "concept_category": c.get("category"),
                "slot": c.get("slot"),
                "description": c.get("description") or "",
                "sdxl_prompt": c.get("sdxl_prompt") or c.get("description") or c.get("name"),
            }
            for k in ("colors", "materials", "silhouette_pose", "features_parts",
                      "props_motifs", "flux_prompt"):
                if _flat(c.get(k)):
                    e[k] = c[k]
            out.append(e)
        path.parent.mkdir(parents=True, exist_ok=True)
        runner.write_json_atomic(path, out)
        return str(path)

    # -- render ----------------------------------------------------------
    def build_render_entries(self, ids, generator: str = "sdxl") -> list:
        items = self.select(ids)
        if not items:
            raise ValueError("no concepts selected")
        flux = prompts.is_flux(generator)
        out = []
        for c in items:
            cat = c.get("render_category") or render_category(c)
            e = {
                "id": c["id"],
                "name": c.get("name") or c["id"],
                "category": cat,
                "slot": c.get("slot") or cat,
                "description": c.get("description") or c.get("name") or c["id"],
                "sdxl_prompt": (c.get("sdxl_prompt") or c.get("description")
                                 or c.get("name") or c["id"]),
                "concept_category": c.get("category"),
            }
            for k in ("colors", "materials", "silhouette_pose", "features_parts", "props_motifs"):
                if _flat(c.get(k)):
                    e[k] = c[k]
            if _flat(c.get("flux_prompt")):
                e["flux_prompt"] = c["flux_prompt"]
            optimized = _flat(c.get("flux_prompt")) if flux else _flat(c.get("sdxl_prompt"))
            if optimized:
                e["prompt_preoptimized"] = True
            out.append(e)
        return out

    def write_render_source(self, ids, generator: str = "sdxl", directory=None) -> str:
        entries = self.build_render_entries(ids, generator)
        d = Path(directory) if directory else (self.path.parent / "uploads")
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"concepts_render_{time.strftime('%Y%m%d_%H%M%S')}.json"
        n = 2
        while p.exists():
            p = d / f"concepts_render_{time.strftime('%Y%m%d_%H%M%S')}_{n}.json"
            n += 1
        runner.write_json_atomic(p, entries)
        return str(p)


# ---------------------------------------------------------------- LLM ops
def optimize_concept(concept: dict, targets=("sdxl", "flux"), guidance: str = "",
                     base_url: str | None = None) -> dict:
    """Generate sdxl_prompt and/or flux_prompt from the concept's structured
    spec. Returns {field: prompt} for the targets that succeeded."""
    targets = [str(t).lower() for t in (targets or ("sdxl", "flux"))]
    src = concept.get("description") or concept.get("name") or ""
    if str(guidance or concept.get("guidance") or "").strip():
        src = f"{src}\nGuidance: {str(guidance or concept.get('guidance')).strip()}"
    out = {}
    if "sdxl" in targets:
        p = prompts.rewrite_prompt(src, base_url=base_url, generator="sdxl",
                                   structured_spec=concept)
        if p:
            import clip_trim
            p = clip_trim.trim_prompt(clip_trim.strip_style_boilerplate(p) or p)
            out["sdxl_prompt"] = p
    if any(prompts.is_flux(t) for t in targets):
        p = prompts.rewrite_prompt(src, base_url=base_url,
                                   generator=prompts.GENERATOR_FLUX,
                                   structured_spec=concept)
        if p:
            out["flux_prompt"] = prompts.cap_flux_prompt(p)
    return out


def qa_summary(inst: dict) -> dict:
    scores = inst.get("scores") if isinstance(inst.get("scores"), dict) else {}
    out = {k: scores.get(k) for k in prompts._QA_FIELDS if scores.get(k) is not None}
    if scores.get("notes"):
        out["notes"] = scores.get("notes")
    if inst.get("user_note"):
        out["user_note"] = inst.get("user_note")
    return out


def concept_from_instance(inst: dict, base_url: str | None = None,
                          also_optimize: bool = True) -> dict:
    """Build a new concept dict (unsaved) from a rendered sprite instance
    using its QA critique + user note."""
    spec = prompts.refine_to_concept(inst, inst.get("scores"), inst.get("user_note") or "",
                                     base_url=base_url)
    base_id = slugify(inst.get("base_id") or inst.get("sprite_id") or inst.get("name") or "sprite")
    short = str(inst.get("short_id") or "").lower()
    data = {
        "name": inst.get("name") or spec.get("name") or base_id,
        "category": spec.get("category") or inst.get("category") or "character",
        "slot": spec.get("slot") or inst.get("category") or "",
        "source": "loop_critique",
        "from_instance_id": inst.get("instance_id"),
        "from_short_id": inst.get("short_id"),
        "from_base_id": inst.get("base_id"),
        "qa_summary": qa_summary(inst),
    }
    for k in SPEC_KEYS:
        data[k] = spec.get(k) or ""
    if also_optimize:
        data.update(optimize_concept(dict(data, name=data["name"]), ("sdxl", "flux"),
                                     base_url=base_url))
    data["_base_id"] = f"{base_id}_refined_{short}" if short else f"{base_id}_refined"
    return data
