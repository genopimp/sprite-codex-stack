# -*- coding: utf-8 -*-
"""Flexible sprite-description intake for the Sprite-Codex harness.

Accepts (auto-detected by content, not extension):
  - JSON arrays            (like tiers_test.json)
  - JSON objects wrapping an array (like archetypes.json with "archetypes")
  - JSONL                  (one JSON object per line)
  - Markdown bullet / heading lists
  - plain text             (one description per line)

Every entry is normalized to:
  {id, name, category, description, sdxl_prompt, ...extras}
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# Baker-valid categories (bake_art.py PART_CATEGORIES).
VALID_CATEGORIES = (
    "body", "armor", "helm", "regalia", "cloak", "weapon", "shield",
    "growth", "effect", "class", "item",
)

# Keys that may wrap the array inside a JSON object.
WRAPPER_KEYS = ("archetypes", "items", "sprites", "entries", "descriptions", "data", "list")

# Keyword hints used to map unknown/missing categories onto baker categories.
# Order matters: first matching group wins. Character hints come first so
# archetype creatures do not get swallowed by e.g. "growth" (mushroom priest).
CATEGORY_HINTS = (
    ("class", (
        "creature", "being", "character", "priest", "knight", "pilgrim", "moth",
        "golem", "ooze", "slime", "construct", "broodmother", "saint", "penitent",
        "cantor", "warrior", "mage", "thief", "hunter", "king", "queen", "witch",
        "druid", "monster", "beast", "entity", "personified", "wraith", "spirit",
        "avatar", "persona", "hero", "villager", "merchant", "smith", "archivist",
        "silhouette:",
    )),
    ("shield", ("shield", "bulwark", "buckler", "targe")),
    ("weapon", ("weapon", "sword", "blade", "staff", "bow", "dagger", "spear",
                "axe", "wand", "mace", "hammer", "scythe", "rapier", "cannon",
                "repeater", "whip", "chisel", "claw")),
    ("helm", ("helm", "helmet", "mask", "hood", "headgear", "crown", "circlet",
              "headpiece", "visor")),
    ("armor", ("armor", "armour", "plate", "mail ", "hauberk", "cuirass",
               "chestpiece", "harness", "carapace")),
    ("cloak", ("cloak", "cape", "mantle", "shawl", "robe", "shroud", "veil")),
    ("regalia", ("regalia", "scepter", "sceptre", "orb", "banner", "throne",
                 "relic crown", "signet", "medallion")),
    ("effect", ("effect", "aura", "particle", "spell fx", "explosion", "projectile",
                "flame trail", "smoke", "glow fx", "shockwave")),
    ("growth", ("growth", "sapling", "sprout", "vine plant", "crystal cluster",
                "mushroom growth", "bud", "bloom stalk")),
    ("body", ("mount", "familiar", "companion beast")),
)


def slugify(text: str) -> str:
    """Stable snake_case id from arbitrary text."""
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:48] or "sprite"


def dedupe_id(base: str, seen: set) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]", "_", base) or "sprite"
    candidate, n = base, 2
    while candidate in seen:
        candidate = f"{base}_{n}"
        n += 1
    seen.add(candidate)
    return candidate


def clean_prompt_text(text: str) -> str:
    """Collapse whitespace and strip markdown emphasis / leading bullets."""
    text = re.sub(r"[*_`]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def build_sdxl_prompt(entry: dict) -> str:
    """Prefer an existing sdxl_prompt; else build from visual_design /
    description / lore / name."""
    existing = entry.get("sdxl_prompt") or entry.get("sdxlPrompt")
    if isinstance(existing, str) and existing.strip():
        return clean_prompt_text(existing)
    for key in ("visual_design", "description", "lore"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            text = clean_prompt_text(val)
            name = entry.get("name")
            if isinstance(name, str) and name.strip() and not text.lower().startswith(name.lower()):
                text = f"{clean_prompt_text(name)}, {text}"
            return text
    name = entry.get("name")
    if isinstance(name, str) and name.strip():
        return clean_prompt_text(name)
    raise ValueError("entry has no usable description text")


def normalize_entry(raw: dict, seen_ids: set) -> dict:
    """Normalize one raw dict entry into {id, name, category, description,
    sdxl_prompt, ...}. Raises ValueError when there is no usable content."""
    if not isinstance(raw, dict):
        raise ValueError("entry is not an object")
    name = raw.get("name") or raw.get("title") or ""
    description = (raw.get("description") or raw.get("visual_design")
                   or raw.get("lore") or raw.get("hook") or "")
    sdxl_prompt = build_sdxl_prompt({**raw, "description": description, "name": name})

    base_id = raw.get("id") or raw.get("slug")
    if isinstance(base_id, str) and base_id.strip():
        base_id = slugify(base_id)
    else:
        base_id = slugify(name) if str(name).strip() else slugify(sdxl_prompt.split(",")[0])

    category = map_category(raw.get("category") or raw.get("category_vibe"),
                            text=f"{name} {description} {sdxl_prompt}")

    out = dict(raw)  # keep extras like archetype / tier
    out["id"] = dedupe_id(base_id, seen_ids)
    out["name"] = (clean_prompt_text(str(name)) if str(name).strip()
                   else out["id"].replace("_", " ").title())
    out["category"] = category
    out["slot"] = raw.get("slot") or category
    out["description"] = (clean_prompt_text(str(description))
                          if str(description).strip() else sdxl_prompt)
    out["sdxl_prompt"] = sdxl_prompt
    return out


def map_category(raw, text: str = "", default: str = "item") -> str:
    """Map an arbitrary category / vibe onto a baker-valid category."""
    if isinstance(raw, str):
        r = raw.strip().lower().replace(" ", "_").replace("-", "_")
        if r in VALID_CATEGORIES:
            return r
        if r:
            for cat, hints in CATEGORY_HINTS:
                if any(h.strip() in r for h in hints):
                    return cat
    blob = " " + (raw if isinstance(raw, str) else "") + " " + text.lower() + " "
    for cat, hints in CATEGORY_HINTS:
        if any(h in blob for h in hints):
            return cat
    return default


# ---------------------------------------------------------------- loaders
def _extract_array(data):
    """Given parsed JSON, return (list_of_dicts, source_key_or_None)."""
    if isinstance(data, list):
        return data, None
    if isinstance(data, dict):
        for key in WRAPPER_KEYS:
            val = data.get(key)
            if isinstance(val, list):
                return val, key
        # fall back: first list-of-dicts value
        for val in data.values():
            if isinstance(val, list) and val and all(isinstance(v, dict) for v in val):
                return val, None
    return None, None


def parse_jsonl(text: str):
    entries = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        obj = json.loads(line)
        if isinstance(obj, dict):
            entries.append(obj)
    return entries


def parse_markdown(text: str):
    """Bullet lists and heading lists. Headings act as names for following
    lines; bullets may carry **Name** - description or 'Name: description'."""
    entries = []
    current_name = ""
    buffer: list = []

    def flush():
        nonlocal buffer
        desc = " ".join(buffer).strip()
        buffer = []
        if current_name and desc:
            entries.append({"name": current_name, "description": desc})
        elif desc:
            entries.append({"description": desc})

    for line in text.splitlines():
        stripped = line.strip()
        heading = re.match(r"^#{1,6}\s+(.*)$", stripped)
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        numbered = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if heading:
            flush()
            current_name = heading.group(1).strip()
        elif bullet or numbered:
            flush()
            body = (bullet or numbered).group(1).strip()
            bold = re.match(r"^\*\*(.+?)\*\*\s*[:\-]?\s*(.*)$", body)
            colon = re.match(r"^(.{2,60}?)\s*[:\-]\s+(.+)$", body)
            if bold and bold.group(2):
                entries.append({"name": bold.group(1).strip(), "description": bold.group(2)})
            elif colon:
                entries.append({"name": colon.group(1).strip(), "description": colon.group(2)})
            else:
                entries.append({"description": body})
            current_name = ""
        elif not stripped:
            flush()
        else:
            if current_name:
                buffer.append(stripped)
            elif entries:
                # continuation of previous plain entry
                entries[-1]["description"] = (entries[-1].get("description", "") + " " + stripped).strip()
    flush()
    return entries


def parse_plain_text(text: str):
    entries = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            entries.append({"description": stripped})
    return entries


def parse_text(text: str) -> list:
    """Auto-detect format and return raw entry dicts."""
    text = text.lstrip("\ufeff").strip()
    if not text:
        return []
    if text[0] in "[{":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if data is not None:
            arr, _ = _extract_array(data)
            if arr is not None:
                return [e for e in arr if isinstance(e, dict)]
        # JSONL fallback
        try:
            return parse_jsonl(text)
        except json.JSONDecodeError:
            pass
    # JSONL whose first line parses but whole file does not
    first = next((l for l in text.splitlines() if l.strip()), "")
    if first.strip().startswith("{"):
        try:
            json.loads(first)
            return parse_jsonl(text)
        except json.JSONDecodeError:
            pass
    if re.search(r"^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s)", text, re.M):
        return parse_markdown(text)
    return parse_plain_text(text)


def parse_file(path) -> list:
    return parse_text(Path(path).read_text(encoding="utf-8-sig", errors="replace"))


def normalize_all(raw_entries: list) -> list:
    seen: set = set()
    out = []
    for raw in raw_entries:
        out.append(normalize_entry(raw, seen))
    return out


def load_and_normalize(path) -> list:
    """Parse + normalize a source file into harness entries."""
    return normalize_all(parse_file(path))