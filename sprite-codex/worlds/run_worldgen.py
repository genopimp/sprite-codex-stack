import os
# -*- coding: utf-8 -*-
"""Minimal, resumable world generator for Sprite-Codex.

Reads worldgen_prompt.md from this folder and asks Monolith Qwen4 (default) or
any OpenAI-compatible endpoint such as xAI grok-4.7 for one original world +
12 beings per request. For xAI:

    python run_worldgen.py --count 20 --endpoint https://api.x.ai/v1 --model grok-4.7 --api-key-env XAI_API_KEY

The key is read from the named environment variable and is never written to disk. Each world gets its own folder:

    worlds\\<nn>_<slug>\\world.md        full world-building prose
    worlds\\<nn>_<slug>\\concepts.json   Concepts-tab importable JSON (+ world metadata)
    worlds\\<nn>_<slug>\\sprites\\       empty, for this world's rendered art

A world index is "done" when <nn>_*\\concepts.json exists, so reruns resume.
Stdlib only.  Usage:  python run_worldgen.py --count 20
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT_PATH = HERE / "worldgen_prompt.md"
INDEX_PATH = HERE / "INDEX.md"
ALL_PATH = HERE / "all_worlds_concepts.json"
LOG_PATH = HERE / "worldgen.log"
NTFY_URL = "https://ntfy.sh/" + (os.environ.get("NTFY_TOPIC") or (open(r"D:\LLM\ntfy_topic.txt").read().strip() if os.path.exists(r"D:\LLM\ntfy_topic.txt") else ""))  # topic kept out of git

WORLD_FIELDS = ("name", "tagline", "premise", "nature", "how_things_work",
                "civilizations", "motivations_and_tensions", "interconnections")
VISUAL_FIELDS = ("description", "materials", "silhouette_pose", "features_parts", "props_motifs")
ALIASES = {
    "features_parts": ("features", "features_and_parts", "anatomy", "anatomy_and_silhouette"),
    "props_motifs": ("props", "motifs", "props_and_motifs", "gear_and_progression_hook"),
    "silhouette_pose": ("silhouette", "pose", "silhouette_and_pose"),
    "materials": ("material", "textures"),
    "description": ("visual_design", "visual_description"),
}
CLICHE_TERMS = (
    "elf", "elves", "elven", "dwarf", "dwarves", "dwarven", "orc", "orcs", "goblin", "goblins",
    "troll", "trolls", "halfling", "dragon", "dragons", "vampire", "vampires", "zombie", "zombies",
    "lich", "liches", "undead", "knight", "knights", "wizard", "wizards", "druid", "druids",
    "steampunk", "cyberpunk", "dungeons and dragons", "d&d", "tolkien", "warhammer", "hobbit",
)
FENCE = "`" * 3


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def slugify(text: str) -> str:
    t = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return t[:48] or "world"


def flat(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return re.sub(r"\s+", " ", v).strip()
    if isinstance(v, (list, tuple)):
        return "; ".join(flat(x) for x in v if flat(x))
    if isinstance(v, dict):
        return "; ".join(f"{k}: {flat(x)}" for k, x in v.items() if flat(x))
    return str(v)


def prose(v) -> str:
    """Keep paragraph breaks for Markdown."""
    if isinstance(v, (list, tuple)):
        return "\n\n".join(prose(x) for x in v if prose(x))
    if isinstance(v, dict):
        return "\n\n".join(f"**{str(k).replace('_', ' ').title()}:** {prose(x)}" for k, x in v.items())
    return str(v or "").strip()


# ---------------------------------------------------------------- discovery
def existing_worlds() -> dict:
    """{index: folder} for every <nn>_* folder that has a concepts.json."""
    found = {}
    for d in sorted(HERE.iterdir()):
        m = re.match(r"^(\d{2})_(.+)$", d.name)
        if d.is_dir() and m and (d / "concepts.json").is_file():
            found.setdefault(int(m.group(1)), d)
    return found


def load_world_json(folder: Path) -> dict:
    try:
        return json.loads((folder / "concepts.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def prior_summary(done: dict) -> str:
    lines = []
    for idx, folder in sorted(done.items()):
        w = load_world_json(folder).get("world") or {}
        premise = flat(w.get("premise") or w.get("tagline") or w.get("nature"))[:300]
        lines.append(f"- {idx:02d}. {flat(w.get('name')) or folder.name}: {premise}")
    return "\n".join(lines)


# ---------------------------------------------------------------- model call
def call_model(args, system: str, user: str):
    import os
    body = {
        "model": args.model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
    }
    # llama.cpp-only knob; xAI rejects unknown fields.
    if "api.x.ai" not in args.endpoint:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {"Content-Type": "application/json"}
    key_env = getattr(args, "api_key_env", None)
    if key_env:
        key = os.environ.get(key_env, "")
        if not key:
            raise RuntimeError(f"environment variable {key_env} is not set")
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(
        args.endpoint.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST")
    with urllib.request.urlopen(req, timeout=args.timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    text = msg.get("content") or ""
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    return text, choice.get("finish_reason")


def parse_json(text: str) -> dict:
    t = (text or "").strip()
    t = re.sub(r"<think>.*?</think>", "", t, flags=re.S).strip()
    fence = re.search(FENCE + r"(?:json)?\s*(.*?)" + FENCE, t, flags=re.S)
    if fence:
        t = fence.group(1).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start >= 0 and end > start:
            return json.loads(t[start:end + 1])
        raise


# ---------------------------------------------------------------- validation
def normalize_colors(c):
    if isinstance(c, dict):
        return {str(k): flat(v) for k, v in c.items() if flat(v)}
    if isinstance(c, (list, tuple)):
        keys = ("primary", "secondary", "accent")
        vals = [flat(x) for x in c if flat(x)]
        return {keys[i] if i < 3 else f"color_{i + 1}": v for i, v in enumerate(vals)}
    s = flat(c)
    return {"primary": s} if s else {}


def normalize(data: dict, idx: int):
    problems = []
    if not isinstance(data, dict):
        return {}, ["top-level JSON is not an object"]
    world = data.get("world")
    if not isinstance(world, dict):
        world = {k: data.get(k) for k in WORLD_FIELDS if k in data}
    concepts = data.get("concepts") or data.get("beings") or []
    if not isinstance(concepts, list):
        concepts = []
    wname = flat(world.get("name"))
    if not wname:
        problems.append("world.name missing")
    prose_len = sum(len(prose(world.get(k))) for k in WORLD_FIELDS[3:])
    if prose_len < 400:
        problems.append(f"world prose too short ({prose_len} chars)")
    world_id = f"{idx:02d}_{slugify(wname)}"
    out_concepts = []
    seen = set()
    for c in concepts:
        if not isinstance(c, dict):
            continue
        c = dict(c)
        for key, alts in ALIASES.items():
            if not flat(c.get(key)):
                for a in alts:
                    if flat(c.get(a)):
                        c[key] = c[a]
                        break
        name = flat(c.get("name"))
        if not name or not flat(c.get("description")):
            continue
        base = slugify(c.get("id") or name)
        cid = f"w{idx:02d}_{base}"
        n = 2
        while cid in seen:
            cid = f"w{idx:02d}_{base}_{n}"
            n += 1
        seen.add(cid)
        cat = flat(c.get("category")).lower() or "character"
        out_concepts.append({
            "id": cid,
            "name": name,
            "category": cat,
            "description": flat(c.get("description")),
            "colors": normalize_colors(c.get("colors") or c.get("palette")),
            "materials": flat(c.get("materials")),
            "silhouette_pose": flat(c.get("silhouette_pose")),
            "features_parts": flat(c.get("features_parts")),
            "props_motifs": flat(c.get("props_motifs")),
            "world_id": world_id,
            "world_name": wname,
            "role": flat(c.get("role")),
            "motivations": flat(c.get("motivations")),
            "relationships": flat(c.get("relationships")),
            "lore": prose(c.get("lore")),
        })
        hook = prose(c.get("gameplay_hook") or c.get("gameplay") or c.get("mechanic_hook"))
        if hook:
            out_concepts[-1]["gameplay_hook"] = hook
    if len(out_concepts) < 10:
        problems.append(f"only {len(out_concepts)} usable concepts")
    thin = [e["name"] for e in out_concepts
            if sum(1 for k in ("colors",) + VISUAL_FIELDS[1:] if e.get(k)) < 3]
    if len(thin) > 2:
        problems.append(f"{len(thin)} concepts missing visual fields")
    blob = json.dumps({"w": world, "c": out_concepts}, ensure_ascii=False).lower()
    hits = sorted({t for t in CLICHE_TERMS if re.search(r"\b" + re.escape(t) + r"\b", blob)})
    world_out = {k: world.get(k, "") for k in WORLD_FIELDS}
    for k, v in world.items():
        world_out.setdefault(k, v)
    if not prose(world_out.get("game_mechanics")):
        for alt in ("mechanics", "game_mechanic", "implementable_mechanics"):
            if prose(world.get(alt)):
                world_out["game_mechanics"] = world.get(alt)
                break
    if not prose(world_out.get("game_mechanics")):
        world_out.pop("game_mechanics", None)  # older worlds (01-14, 21) simply lack it
    if not prose(world_out.get("global_dynamics")):
        for alt in ("global_procedural_dynamics", "procedural_dynamics", "world_dynamics"):
            if prose(world.get(alt)):
                world_out["global_dynamics"] = world.get(alt)
                break
    if not prose(world_out.get("global_dynamics")):
        world_out.pop("global_dynamics", None)  # optional for older worlds
    world_out["world_id"] = world_id
    world_out["index"] = idx
    if hits:
        world_out["cliche_warnings"] = hits
    return {"world": world_out, "concepts": out_concepts}, problems


# ---------------------------------------------------------------- output
def colors_text(c) -> str:
    if isinstance(c, dict):
        return ", ".join(f"{k}: {v}" for k, v in c.items())
    return flat(c)


def world_markdown(idx: int, data: dict) -> str:
    w = data["world"]
    cs = data["concepts"]
    L = [f"# {idx:02d}. {flat(w.get('name'))}", ""]
    if flat(w.get("tagline")):
        L += [f"*{flat(w.get('tagline'))}*", ""]
    if flat(w.get("premise")):
        L += [f"**Premise:** {flat(w.get('premise'))}", ""]
    for key, title in (("nature", "The Nature of the World"),
                       ("how_things_work", "How Things Work"),
                       ("civilizations", "Civilizations and Factions"),
                       ("motivations_and_tensions", "Core Motivations and Tensions"),
                       ("interconnections", "How the Beings Interlock"),
                       ("game_mechanics", "Foundational Systems"),
                       ("global_dynamics", "Global & Procedural Dynamics")):
        if prose(w.get(key)):
            L += [f"## {title}", "", prose(w.get(key)), ""]
    L += ["## Relationship Web", ""]
    for c in cs:
        if c.get("relationships"):
            L.append(f"- **{c['name']}** — {c['relationships']}")
    L += ["", f"## Beings ({len(cs)})", ""]
    for i, c in enumerate(cs, 1):
        L += [f"### {i}. {c['name']}", "",
              f"- **Concept id:** `{c['id']}`  |  **Category:** {c['category']}"]
        for key, label in (("role", "Role"), ("motivations", "Motivations"),
                           ("relationships", "Relationships"),
                           ("gameplay_hook", "Gameplay hook")):
            if c.get(key):
                L.append(f"- **{label}:** {c[key]}")
        L.append("")
        if c.get("lore"):
            L += [c["lore"], ""]
        L += ["**Sprite spec (64x64):**", "",
              f"- **Description:** {c.get('description', '')}",
              f"- **Colors:** {colors_text(c.get('colors'))}",
              f"- **Materials:** {c.get('materials', '')}",
              f"- **Silhouette / pose:** {c.get('silhouette_pose', '')}",
              f"- **Features / parts:** {c.get('features_parts', '')}",
              f"- **Props / motifs:** {c.get('props_motifs', '')}", ""]
    return "\n".join(L).rstrip() + "\n"


def write_world(idx: int, data: dict) -> Path:
    folder = HERE / data["world"]["world_id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sprites").mkdir(exist_ok=True)
    (folder / "world.md").write_text(world_markdown(idx, data), encoding="utf-8")
    (folder / "concepts.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder


def rebuild_indexes() -> int:
    done = existing_worlds()
    rows = ["# Sprite-Codex Worlds", "",
            f"Generated worlds: {len(done)}. Updated {datetime.now().strftime('%Y-%m-%d %H:%M')}.", "",
            "Each world folder holds `world.md` (lore), `concepts.json` (import into the Concepts tab), and `sprites\\`.", "",
            "| # | World | Premise | Beings | Files |",
            "|---|---|---|---|---|"]
    combined = {"worlds": [], "concepts": []}
    for idx, folder in sorted(done.items()):
        data = load_world_json(folder)
        w = data.get("world") or {}
        cs = data.get("concepts") or []
        name = flat(w.get("name")) or folder.name
        premise = flat(w.get("premise") or w.get("tagline")).replace("|", "/")
        rows.append(f"| {idx:02d} | [{name}]({folder.name}/world.md) | {premise} | {len(cs)} | "
                    f"[world.md]({folder.name}/world.md) · [concepts.json]({folder.name}/concepts.json) · "
                    f"[sprites]({folder.name}/sprites/) |")
        combined["worlds"].append({"index": idx, "folder": folder.name, **w})
        combined["concepts"].extend(cs)
    INDEX_PATH.write_text("\n".join(rows) + "\n", encoding="utf-8")
    ALL_PATH.write_text(json.dumps(combined, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(done)


def notify(title: str, message: str) -> None:
    try:
        req = urllib.request.Request(NTFY_URL, data=message.encode("utf-8"),
                                     headers={"Title": title, "Tags": "art"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            log(f"ntfy notification sent (HTTP {resp.status})")
    except Exception as e:  # noqa: BLE001
        log(f"ntfy notification failed: {e}")


# ---------------------------------------------------------------- main
def generate_world(args, system: str, idx: int, count: int, done: dict) -> bool:
    prior = prior_summary(done)
    user = [f"World number: {idx} of {count}.",
            "Invent one completely original world and its 12 beings, following every rule above.",
            "Return only the JSON object."]
    if prior:
        user += ["", "Worlds already generated. Your new world must be wildly distinct from ALL of them "
                 "in premise, physics, ecology, beings, and visual style:", prior]
    start = time.time()
    feedback = ""
    for attempt in range(1, args.retries + 1):
        log(f"World {idx:02d}: attempt {attempt}/{args.retries} requesting from {args.model}...")
        finish = None
        try:
            text, finish = call_model(args, system, "\n".join(user) + feedback)
            data = parse_json(text)
            norm, problems = normalize(data, idx)
        except Exception as e:  # noqa: BLE001
            problems, norm = [f"{type(e).__name__}: {e}"], {}
            try:
                (HERE / f"failed_{idx:02d}_attempt{attempt}.txt").write_text(locals().get("text") or "", encoding="utf-8")
            except OSError:
                pass
        if not problems:
            folder = write_world(idx, norm)
            total = rebuild_indexes()
            warn = norm["world"].get("cliche_warnings")
            log(f"World {idx:02d}: saved '{flat(norm['world'].get('name'))}' -> {folder.name}\\ "
                f"({len(norm['concepts'])} beings, {time.time() - start:.0f}s, finish={finish})"
                + (f" cliche warnings: {warn}" if warn else "") + f"; {total} worlds on disk")
            return True
        log(f"World {idx:02d}: attempt {attempt} rejected: {'; '.join(problems)} (finish={finish})")
        feedback = ("\n\nYour previous answer was invalid (" + "; ".join(problems) +
                    "). Return one complete valid JSON object with full world prose and 12 concepts.")
    log(f"World {idx:02d}: FAILED after {args.retries} attempts ({time.time() - start:.0f}s)")
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--endpoint", default="http://192.168.53.51:8080/v1")
    ap.add_argument("--model", default="qwen4-35b-a3b")
    ap.add_argument("--temperature", type=float, default=0.92)
    ap.add_argument("--max-tokens", type=int, default=16000)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--api-key-env", default=None,
                    help="Name of an environment variable holding a bearer token (e.g. XAI_API_KEY). "
                         "Omit for local Monolith Qwen4.")
    args = ap.parse_args()

    system = PROMPT_PATH.read_text(encoding="utf-8")
    if "\n---\n" in system:  # strip the human-facing usage notes above the rule
        system = system.split("\n---\n", 1)[1].strip()
    log(f"=== worldgen start: target {args.count} worlds, endpoint {args.endpoint}, temp {args.temperature}")
    run_start = time.time()
    failed = []
    for idx in range(1, args.count + 1):
        done = existing_worlds()
        if idx in done:
            log(f"World {idx:02d}: already exists ({done[idx].name}\\concepts.json), skipping")
            continue
        if not generate_world(args, system, idx, args.count, done):
            failed.append(idx)
    total = rebuild_indexes()
    elapsed = time.time() - run_start
    complete = all(i in existing_worlds() for i in range(1, args.count + 1))
    log(f"=== worldgen end: {total} worlds on disk, failed={failed or 'none'}, elapsed {elapsed:.0f}s")
    if complete and args.count >= 20 and not args.no_notify:  # no ping for smoke tests
        beings = len(json.loads(ALL_PATH.read_text(encoding="utf-8")).get("concepts", []))
        notify("Sprite-Codex worldgen complete",
               f"All {args.count} worlds generated ({beings} beings). See {HERE}\\INDEX.md")
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
