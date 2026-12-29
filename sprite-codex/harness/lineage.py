# -*- coding: utf-8 -*-
"""Per-instance sprite pool curation + family lineage for the harness.

Backed by `<runs_dir>/pool.json` (written with runner.write_json_atomic so it
is safe on Windows).

Schema version 2 (per instance):
  Every rendered sprite variant is its own *instance* with a unique
  `instance_id = "<run_id>:<sprite_id>"` where `sprite_id` is the rendered
  file stem (e.g. `mycelial_cantor_v0`).  Each instance also carries a short,
  deterministic display id (`short_id`, e.g. `SP-4F9A2C`) derived from its
  instance_id so one specific image can be referred to / dispositioned.

  `base_id` is the broader archetype / category family (e.g.
  `mycelial_cantor`).  All instances sharing a base_id form one family whose
  lineage can be viewed together, while Loop / Final / Drop + tweak notes are
  stored per instance.

  Refined children link to the exact parent instance they were refined from
  via `parent_instance_id`.

Legacy schema version 1 (keyed by archetype, status per archetype) is migrated
automatically on load: every generation record becomes an instance, and an
archetype-level status / user_note is carried over to the variant that was
selected for it (or the archetype's best variant when none was picked).
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from datetime import datetime
from pathlib import Path

STATUSES = ("unreviewed", "loop", "final", "dropped")
POOL_FILE = "pool.json"
SCHEMA_VERSION = 2
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_LOCK = threading.RLock()


def _write_json(path: Path, obj) -> None:
    # Lazy import: runner imports this module.
    try:
        import runner  # noqa: WPS433
        runner.write_json_atomic(path, obj)
    except ImportError:  # pragma: no cover
        path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _overall(rec: dict):
    if not isinstance(rec, dict):
        return None
    s = rec.get("scores")
    if isinstance(s, dict) and isinstance(s.get("overall"), (int, float)) \
            and not isinstance(s.get("overall"), bool):
        return float(s["overall"])
    return None


def _int(v, default=None):
    try:
        if isinstance(v, bool):
            return default
        return int(v)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- identifiers
def make_sprite_id(entry_id, variant) -> str:
    """Rendered file stem for one variant: '<entry id>_v<k>'."""
    return f"{entry_id}_v{_int(variant, 0)}"


def make_instance_id(run_id, sprite_id) -> str:
    return f"{run_id}:{sprite_id}"


def short_id_for(instance_id: str, length: int = 6) -> str:
    """Deterministic short display id, e.g. 'SP-4F9A2C'."""
    digest = hashlib.sha1(str(instance_id).encode("utf-8")).hexdigest().upper()
    return "SP-" + digest[:length]


def assign_short_id(instances: dict, instance_id: str) -> str:
    """Short id for instance_id, unique among existing instances (extends the
    hex prefix on the rare collision; keeps an already assigned id)."""
    cur = instances.get(instance_id)
    if isinstance(cur, dict) and cur.get("short_id"):
        return cur["short_id"]
    used = {v.get("short_id") for k, v in instances.items()
            if isinstance(v, dict) and k != instance_id}
    digest = hashlib.sha1(str(instance_id).encode("utf-8")).hexdigest().upper()
    for n in range(6, len(digest) + 1):
        cand = "SP-" + digest[:n]
        if cand not in used:
            return cand
    n = 2  # pragma: no cover - practically unreachable
    while f"SP-{digest}-{n}" in used:
        n += 1
    return f"SP-{digest}-{n}"


def stamp_record_ids(rec: dict, entry: dict | None = None, run_id: str | None = None) -> dict:
    """Add base_id / sprite_id / instance_id / short_id (+ parent ids) to a
    results.json record in place. Deterministic; never raises."""
    try:
        entry = entry or {}
        rid = str(rec.get("run_id") or run_id or "")
        iid = str(rec.get("id") or "")
        variant = _int(rec.get("variant"), 0)
        base_id = str(rec.get("base_id") or entry.get("base_id") or iid)
        sprite_id = str(rec.get("sprite_id") or make_sprite_id(iid, variant))
        inst = make_instance_id(rid, sprite_id)
        rec["base_id"] = base_id
        rec["sprite_id"] = sprite_id
        rec["instance_id"] = inst
        if not rec.get("short_id"):
            rec["short_id"] = short_id_for(inst)
        parent = rec.get("parent_instance_id") or entry.get("parent_instance_id")
        if parent:
            rec["parent_instance_id"] = str(parent)
            if entry.get("parent_short_id") and str(parent) == str(entry.get("parent_instance_id")):
                rec["parent_short_id"] = entry.get("parent_short_id")
            else:
                rec["parent_short_id"] = short_id_for(str(parent))
        if rec.get("generation") is None:
            rec["generation"] = entry.get("generation") if entry.get("generation") is not None else 1
    except Exception:  # noqa: BLE001
        pass
    return rec


class LineageStore:
    """Thread-safe per-instance pool/lineage store rooted at one runs directory."""

    def __init__(self, runs_dir):
        self.runs_dir = Path(runs_dir)
        self.path = self.runs_dir / POOL_FILE

    # ------------------------------------------------------------ io
    def _read_raw(self):
        if not self.path.exists():
            return None
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            return None

    def _load(self) -> dict:
        raw = self._read_raw()
        if isinstance(raw, dict) and _int(raw.get("schema_version"), 1) >= 2 \
                and isinstance(raw.get("instances"), dict):
            raw.setdefault("ingested_runs", {})
            return raw
        data = {"schema_version": SCHEMA_VERSION, "instances": {}, "ingested_runs": {},
                "legacy_families": {}}
        if isinstance(raw, dict) and isinstance(raw.get("sprites"), dict):
            self._migrate_legacy(data, raw)
        return data

    def _migrate_legacy(self, data: dict, raw: dict) -> None:
        """Convert a v1 archetype-keyed pool into per-instance records."""
        legacy = data.setdefault("legacy_families", {})
        for base_id, sp in raw["sprites"].items():
            if not isinstance(sp, dict):
                continue
            base_id = str(base_id)
            gens = [g for g in (sp.get("generations") or []) if isinstance(g, dict)]
            made = []
            for g in gens:
                inst = self._instance_from_legacy_gen(data, base_id, sp, g)
                if inst is not None:
                    made.append(inst)
            status = str(sp.get("status") or "unreviewed")
            if status not in STATUSES:
                status = "unreviewed"
            note = str(sp.get("user_note") or "")
            legacy[base_id] = {"status": status, "user_note": note,
                               "selected_variant": sp.get("selected_variant")}
            if not made or (status == "unreviewed" and not note):
                continue
            target = self._legacy_target(made, sp.get("selected_variant"))
            if target is None:
                continue
            if status != "unreviewed":
                target["status"] = status
                target["migrated_from_family_status"] = True
            if note:
                target["user_note"] = note[:2000]

        data["migrated_from_schema"] = _int(raw.get("version"), 1)

    def _legacy_target(self, made: list, sel):
        if isinstance(sel, dict) and sel.get("run_id"):
            for inst in made:
                if str(inst.get("run_id")) == str(sel.get("run_id")) and \
                        _int(inst.get("variant"), 0) == _int(sel.get("variant"), 0):
                    return inst
        return self._best(made)

    def _instance_from_legacy_gen(self, data, base_id, sp, g):
        run_id = str(g.get("run_id") or "")
        if not run_id:
            return None
        variant = _int(g.get("variant"), 0)
        entry_id = str(g.get("entry_id") or base_id)
        sprite_id = str(g.get("sprite_id") or make_sprite_id(entry_id, variant))
        iid = make_instance_id(run_id, sprite_id)
        instances = data["instances"]
        if iid in instances:
            return instances[iid]
        parent_run = g.get("parent_run_id")
        parent_var = g.get("parent_variant")
        parent_iid = g.get("parent_instance_id")
        if not parent_iid and parent_run:
            parent_iid = make_instance_id(str(parent_run), make_sprite_id(base_id, parent_var))
        inst = {
            "instance_id": iid,
            "short_id": None,
            "run_id": run_id,
            "sprite_id": sprite_id,
            "entry_id": entry_id,
            "base_id": base_id,
            "variant": variant,
            "name": sp.get("name") or base_id,
            "category": sp.get("category") or "item",
            "description": sp.get("description") or "",
            "status": "unreviewed",
            "user_note": "",
            "generation": max(1, _int(g.get("gen"), 1)),
            "parent_instance_id": parent_iid or None,
            "generator": g.get("generator"),
            "prompt": g.get("sdxl_prompt") or "",
            "image_url": g.get("image"),
            "banded_image": g.get("banded_image"),
            "scores": g.get("scores") if isinstance(g.get("scores"), dict) else None,
            "error": g.get("error"),
            "refinement_note": g.get("refinement_note"),
            "created": g.get("timestamp") or _now_iso(),
        }
        inst["short_id"] = assign_short_id(instances, iid)
        instances[iid] = inst
        return inst

    def _save(self, data: dict) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        data["schema_version"] = SCHEMA_VERSION
        data["updated"] = _now_iso()
        _write_json(self.path, data)

    # ------------------------------------------------------------ backfill
    def _run_dirs(self) -> list:
        if not self.runs_dir.exists():
            return []
        out = []
        for d in self.runs_dir.iterdir():
            try:
                if d.is_dir() and _RUN_ID_RE.match(d.name) and (d / "results.json").exists():
                    out.append(d)
            except OSError:
                continue
        return sorted(out, key=lambda d: d.name)

    @staticmethod
    def _read_json(p: Path, default):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return default

    def backfill(self) -> int:
        """Ingest results.json of every run not fully ingested yet, and persist
        a pending legacy migration. Returns the number of records touched."""
        with _LOCK:
            raw = self._read_raw()
            needs_migration = self.path.exists() and not (
                isinstance(raw, dict) and _int(raw.get("schema_version"), 1) >= 2
                and isinstance(raw.get("instances"), dict))
            data = self._load()
            changed = 1 if needs_migration else 0
            for d in self._run_dirs():
                results = self._read_json(d / "results.json", None)
                if not isinstance(results, list):
                    continue
                state = self._read_json(d / "state.json", {})
                if not isinstance(state, dict):
                    state = {}
                terminal = str(state.get("stage") or "") in (
                    "done", "failed", "cancelled") or not state
                marker = data.setdefault("ingested_runs", {})
                prev = marker.get(d.name)
                try:
                    mtime = (d / "results.json").stat().st_mtime
                except OSError:
                    mtime = None
                if isinstance(prev, dict) and prev.get("complete") and \
                        prev.get("mtime") == mtime and prev.get("n") == len(results) \
                        and prev.get("schema") == SCHEMA_VERSION:
                    continue
                entries = self._read_json(d / "entries.json", [])
                changed += self._ingest_results(data, d.name, results, entries, state)
                marker[d.name] = {"complete": bool(terminal), "mtime": mtime,
                                  "n": len(results), "schema": SCHEMA_VERSION}
                changed += 1
            if self._link_parents(data):
                changed += 1
            if changed:
                self._save(data)
            return changed

    # ------------------------------------------------------------ ingest
    def _entry_meta(self, entries, entry_id: str) -> dict:
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, dict) and str(e.get("id")) == entry_id:
                    return e
        return {}

    def _ingest_results(self, data: dict, run_id: str, results: list,
                        entries, state: dict) -> int:
        n = 0
        ts_default = state.get("created") if isinstance(state, dict) else None
        run_gen = state.get("generator") if isinstance(state, dict) else None
        for rec in results:
            if not isinstance(rec, dict) or not rec.get("id"):
                continue
            if run_gen and not rec.get("generator"):
                rec = dict(rec, generator=run_gen)
            meta = self._entry_meta(entries, str(rec["id"]))
            if self._upsert(data, run_id, rec, meta, ts_default):
                n += 1
        return n

    def _upsert(self, data: dict, run_id: str, rec: dict, meta: dict,
                ts_default=None) -> bool:
        entry_id = str(rec["id"])
        variant = _int(rec.get("variant"), 0)
        run_id = str(rec.get("run_id") or run_id)
        base_id = str(rec.get("base_id") or meta.get("base_id") or entry_id)
        sprite_id = str(rec.get("sprite_id") or make_sprite_id(entry_id, variant))
        iid = make_instance_id(run_id, sprite_id)
        instances = data["instances"]
        existing = instances.get(iid)
        if not isinstance(existing, dict):
            existing = None

        gen = _int(rec.get("generation"), None)
        if gen is None:
            gen = _int(meta.get("generation"), None)
        parent_gen = rec.get("parent_gen", meta.get("parent_gen"))
        if gen is None:
            gen = (_int(parent_gen, 0) + 1) if parent_gen is not None else 1
        gen = max(1, gen)

        explicit_parent = rec.get("parent_instance_id") or meta.get("parent_instance_id")
        parent_iid = explicit_parent
        parent_run = rec.get("parent_run_id", meta.get("parent_run_id"))
        parent_var = rec.get("parent_variant", meta.get("parent_variant"))
        if not parent_iid and parent_run:
            parent_iid = make_instance_id(str(parent_run), make_sprite_id(base_id, parent_var))
        if gen <= 1 and not parent_run and not explicit_parent:
            parent_iid = None

        new = {
            "instance_id": iid,
            "run_id": run_id,
            "sprite_id": sprite_id,
            "entry_id": entry_id,
            "base_id": base_id,
            "variant": variant,
            "name": rec.get("name") or meta.get("name") or base_id,
            "category": rec.get("category") or meta.get("category") or "item",
            "description": rec.get("description") or meta.get("description") or "",
            "generation": gen,
            "parent_instance_id": str(parent_iid) if parent_iid else None,
            "prompt": rec.get("sdxl_prompt") or meta.get("sdxl_prompt") or "",
            "image_url": rec.get("image"),
            "banded_image": rec.get("banded_image"),
            "scores": rec.get("scores") if isinstance(rec.get("scores"), dict) else None,
            "error": rec.get("error"),
            "refinement_note": rec.get("refinement_note", meta.get("refinement_note")),
            # SH4: keep render_mode on the instance so tile/backdrop cards
            # can offer the 3x3 seam preview in the Pool view as well.
            "render_mode": rec.get("render_mode") or meta.get("render_mode"),
        }
        generator = rec.get("generator") or meta.get("generator")
        if generator:
            new["generator"] = str(generator)

        if existing is None:
            used = {v.get("short_id") for v in instances.values() if isinstance(v, dict)}
            if rec.get("short_id") and rec.get("short_id") not in used:
                new["short_id"] = rec["short_id"]
            else:
                new["short_id"] = assign_short_id(instances, iid)
            new["status"] = "unreviewed"
            new["user_note"] = ""
            new["created"] = ts_default or _now_iso()
            if not new.get("generator"):
                new["generator"] = None
            instances[iid] = new
            return True
        changed = False
        for k, v in new.items():
            if existing.get(k) != v:
                existing[k] = v
                changed = True
        if not existing.get("short_id"):
            existing["short_id"] = assign_short_id(instances, iid)
            changed = True
        if existing.get("status") not in STATUSES:
            existing["status"] = "unreviewed"
            changed = True
        existing.setdefault("user_note", "")
        return changed

    def record_result(self, run_id: str, rec: dict, entry: dict | None = None) -> None:
        """Record/refresh one scored result as an instance. Never raises."""
        try:
            if not isinstance(rec, dict) or not rec.get("id"):
                return
            with _LOCK:
                data = self._load()
                self._upsert(data, str(run_id), rec, entry or {})
                self._link_parents(data)
                self._save(data)
        except Exception as exc:  # noqa: BLE001 - lineage must never break a run
            print(f"[warn] lineage record failed: {exc}")

    # ------------------------------------------------------------ derived
    def _link_parents(self, data: dict) -> bool:
        """Make sure parent_instance_id points at a real instance when the
        parent can be identified; fill short ids."""
        changed = False
        instances = data["instances"]
        for iid, inst in instances.items():
            if not isinstance(inst, dict):
                continue
            if not inst.get("short_id"):
                inst["short_id"] = assign_short_id(instances, iid)
                changed = True
            p = inst.get("parent_instance_id")
            if p and p not in instances:
                # Legacy parent guess "<run>:<base>_v<k>" may miss when the
                # parent was itself a refined child with a unique entry id.
                run = str(p).split(":", 1)[0]
                tail = str(p).rsplit("_v", 1)[-1]
                cands = [x for x in instances.values() if isinstance(x, dict)
                         and str(x.get("run_id")) == run
                         and x.get("base_id") == inst.get("base_id")
                         and _int(x.get("variant"), 0) == _int(tail, -1)]
                if len(cands) == 1:
                    inst["parent_instance_id"] = cands[0]["instance_id"]
                    changed = True
        return changed

    @staticmethod
    def _best(cands: list):
        if not cands:
            return None
        scored = [c for c in cands if _overall(c) is not None]
        if scored:
            return max(scored, key=lambda c: (_overall(c), str(c.get("run_id")),
                                             -_int(c.get("variant"), 0)))
        return sorted(cands, key=lambda c: (str(c.get("run_id")), _int(c.get("variant"), 0)))[0]

    def _decorate(self, inst: dict, instances: dict, fam_counts: dict | None = None) -> dict:
        out = copy.deepcopy(inst)
        out["overall"] = _overall(inst)
        s = inst.get("scores")
        out["feedback"] = (s.get("notes") if isinstance(s, dict) else None) or inst.get("error")
        p = inst.get("parent_instance_id")
        parent = instances.get(p) if p else None
        prev = _overall(parent) if isinstance(parent, dict) else None
        cur = out["overall"]
        out["score_delta"] = round(cur - prev, 2) if cur is not None and prev is not None else None
        out["parent_short_id"] = parent.get("short_id") if isinstance(parent, dict) else (
            short_id_for(p) if p else None)
        out["parent_sprite_id"] = parent.get("sprite_id") if isinstance(parent, dict) else None
        out["image"] = inst.get("image_url")
        out["sdxl_prompt"] = inst.get("prompt")
        out["gen"] = inst.get("generation")
        out["id"] = inst.get("base_id")
        if fam_counts is not None:
            out["family_size"] = fam_counts.get(inst.get("base_id"), 1)
        out["ready_to_review"] = bool(inst.get("status", "unreviewed") == "unreviewed"
                                     and _int(inst.get("generation"), 1) >= 2)
        return out

    @staticmethod
    def _family_counts(instances: dict) -> dict:
        counts: dict = {}
        for inst in instances.values():
            if isinstance(inst, dict):
                b = inst.get("base_id")
                counts[b] = counts.get(b, 0) + 1
        return counts

    @staticmethod
    def _rank_key(d: dict):
        ov = d.get("overall")
        return (ov is None, -(ov or 0), str(d.get("base_id")), str(d.get("run_id")),
                _int(d.get("variant"), 0))

    def _resolve(self, instances: dict, key: str):
        """Find one instance by instance_id, short_id, or '<run_id>/<sprite_id>'."""
        key = str(key or "").strip()
        if not key:
            return None
        if isinstance(instances.get(key), dict):
            return instances[key]
        up = key.upper()
        if up.startswith("SP-"):
            for inst in instances.values():
                if isinstance(inst, dict) and str(inst.get("short_id") or "").upper() == up:
                    return inst
        if "/" in key:
            alt = key.replace("/", ":", 1)
            if isinstance(instances.get(alt), dict):
                return instances[alt]
        return None

    # ------------------------------------------------------------ public reads
    def get_pool(self, backfill: bool = True, filter: str | None = None) -> dict:
        if backfill:
            self.backfill()
        with _LOCK:
            data = self._load()
            instances = data["instances"]
            fam = self._family_counts(instances)
            counts = {"active": 0, "loop": 0, "final": 0, "dropped": 0,
                      "unreviewed": 0, "total": 0}
            out = []
            for iid in instances:
                inst = instances[iid]
                if not isinstance(inst, dict):
                    continue
                d = self._decorate(inst, instances, fam)
                st = d.get("status") or "unreviewed"
                counts["total"] += 1
                counts[st] = counts.get(st, 0) + 1
                if st != "dropped":
                    counts["active"] += 1
                out.append(d)
            out.sort(key=self._rank_key)
            f = str(filter or "all").strip().lower()
            if f == "active":
                shown = [d for d in out if (d.get("status") or "unreviewed") != "dropped"]
            elif f in ("loop", "final", "dropped", "unreviewed"):
                shown = [d for d in out if (d.get("status") or "unreviewed") == f]
            else:
                f = "all"
                shown = out
            return {"schema_version": SCHEMA_VERSION, "instances": shown,
                    "sprites": shown, "counts": counts, "family_counts": fam,
                    "families": len(fam), "filter": f,
                    "updated": data.get("updated")}

    def get_instance(self, key: str):
        with _LOCK:
            data = self._load()
            inst = self._resolve(data["instances"], key)
            if inst is None:
                return None
            return self._decorate(inst, data["instances"], self._family_counts(data["instances"]))

    # backwards-compatible alias
    get_sprite = get_instance

    def get_lineage(self, key: str) -> dict | None:
        """Full family of instances sharing a base_id, grouped by generation.
        `key` may be a base_id, an instance_id or a short_id."""
        self.backfill()
        with _LOCK:
            data = self._load()
            instances = data["instances"]
            key = str(key or "").strip()
            base_id = None
            focus = None
            inst = self._resolve(instances, key)
            if inst is not None:
                base_id = inst.get("base_id")
                focus = inst.get("instance_id")
            elif any(isinstance(x, dict) and x.get("base_id") == key for x in instances.values()):
                base_id = key
            elif key in (data.get("legacy_families") or {}):
                base_id = key
            if base_id is None:
                return None
            fam = self._family_counts(instances)
            members = [self._decorate(x, instances, fam) for x in instances.values()
                       if isinstance(x, dict) and x.get("base_id") == base_id]
            members.sort(key=lambda d: (_int(d.get("generation"), 1), str(d.get("created") or ""),
                                        str(d.get("run_id")), str(d.get("sprite_id"))))
            groups: dict = {}
            for m in members:
                groups.setdefault(_int(m.get("generation"), 1), []).append(m)
            generations = [{"generation": g, "instances": groups[g]} for g in sorted(groups)]
            legacy = (data.get("legacy_families") or {}).get(base_id)
            name = members[0].get("name") if members else base_id
            return {
                "base_id": base_id,
                "id": base_id,
                "name": name,
                "focus_instance_id": focus,
                "family_size": len(members),
                "instances": members,
                "generations": generations,
                "latest_gen": max(groups) if groups else None,
                "legacy": legacy,
            }

    # ------------------------------------------------------------ curation
    def resolve_curation_target(self, instance_id=None, short_id=None, base_id=None,
                                legacy_id=None, run_id=None, variant=None) -> str:
        """Return the instance_id a curation request refers to.
        Raises ValueError (bad request) or KeyError (unknown)."""
        with _LOCK:
            instances = self._load()["instances"]
            for key in (instance_id, short_id):
                if key:
                    inst = self._resolve(instances, key)
                    if inst is None:
                        raise KeyError(str(key))
                    return inst["instance_id"]
            if legacy_id:
                inst = self._resolve(instances, legacy_id)
                if inst is not None:
                    return inst["instance_id"]
                base_id = base_id or legacy_id
            if base_id:
                base_id = str(base_id)
                fam = [x for x in instances.values()
                       if isinstance(x, dict) and x.get("base_id") == base_id]
                if not fam:
                    raise KeyError(base_id)
                if run_id:
                    for x in fam:
                        if str(x.get("run_id")) == str(run_id) and \
                                _int(x.get("variant"), 0) == _int(variant, 0):
                            return x["instance_id"]
                    raise KeyError(f"{base_id} in run {run_id} v{variant}")
                if len(fam) == 1:
                    return fam[0]["instance_id"]
                raise ValueError(
                    f"'{base_id}' is a family of {len(fam)} sprite instances; "
                    "pass instance_id (or short_id) to curate one specific sprite")
            raise ValueError("instance_id is required")

    def set_status(self, key: str, status: str, user_note=None, **_ignored) -> dict:
        status = str(status or "").strip().lower()
        if status not in STATUSES:
            raise ValueError(f"invalid status '{status}' (use loop, final, dropped or unreviewed)")
        with _LOCK:
            data = self._load()
            inst = self._resolve(data["instances"], key)
            if inst is None:
                raise KeyError(str(key))
            inst["status"] = status
            if user_note is not None:
                inst["user_note"] = str(user_note)[:2000]
            inst["status_updated"] = _now_iso()
            self._save(data)
            return self._decorate(inst, data["instances"], self._family_counts(data["instances"]))

    def set_note(self, key: str, user_note: str) -> dict:
        """Save the optional guidance note on one instance without changing status."""
        with _LOCK:
            data = self._load()
            inst = self._resolve(data["instances"], key)
            if inst is None:
                raise KeyError(str(key))
            inst["user_note"] = str(user_note or "")[:2000]
            self._save(data)
            return self._decorate(inst, data["instances"], self._family_counts(data["instances"]))

    # ------------------------------------------------------------ loop input
    def loop_candidates(self, instance_ids=None) -> list:
        """Instances to refine. Default: every instance with status == loop.
        Explicit ids (instance_id or short_id; a base_id is accepted only when
        it names exactly one instance): those instances, except final/dropped."""
        self.backfill()
        with _LOCK:
            data = self._load()
            instances = data["instances"]
            picked = []
            if instance_ids:
                seen = set()
                for key in instance_ids:
                    inst = self._resolve(instances, key)
                    if inst is None:
                        fam = [x for x in instances.values()
                               if isinstance(x, dict) and x.get("base_id") == str(key)]
                        if len(fam) == 1:
                            inst = fam[0]
                        elif len(fam) > 1:
                            raise ValueError(
                                f"'{key}' is a family of {len(fam)} instances; pass instance_ids")
                    if inst is None:
                        continue
                    if inst["instance_id"] in seen:
                        continue
                    seen.add(inst["instance_id"])
                    if inst.get("status") not in ("final", "dropped"):
                        picked.append(inst)
            else:
                for iid in sorted(instances):
                    inst = instances[iid]
                    if isinstance(inst, dict) and inst.get("status") == "loop":
                        picked.append(inst)
            picked.sort(key=lambda x: (str(x.get("base_id")), _int(x.get("generation"), 1),
                                       str(x.get("run_id")), str(x.get("sprite_id"))))
            entries = []
            per_base: dict = {}
            for inst in picked:
                base_id = str(inst.get("base_id"))
                pgen = _int(inst.get("generation"), 1)
                child_gen = pgen + 1
                n = per_base.get(base_id, 0)
                per_base[base_id] = n + 1
                # Unique entry id per looped parent so two looped siblings of
                # the same archetype never collide on sprite ids / filenames.
                entry_id = f"{base_id}_g{child_gen}_{n}"
                cat = inst.get("category") or "item"
                scores = inst.get("scores") if isinstance(inst.get("scores"), dict) else {}
                entries.append({
                    "id": entry_id,
                    "base_id": base_id,
                    "name": inst.get("name") or base_id,
                    "category": cat,
                    "slot": cat,
                    "description": inst.get("description") or inst.get("prompt") or "",
                    "sdxl_prompt": inst.get("prompt") or inst.get("description") or "",
                    "previous_prompt": inst.get("prompt") or "",
                    "previous_qa": scores,
                    "previous_error": inst.get("error"),
                    "user_note": inst.get("user_note") or "",
                    "parent_gen": pgen,
                    "parent_run_id": inst.get("run_id"),
                    "parent_variant": _int(inst.get("variant"), 0),
                    "parent_instance_id": inst["instance_id"],
                    "parent_short_id": inst.get("short_id"),
                    "parent_sprite_id": inst.get("sprite_id"),
                    "generation": child_gen,
                })
            return entries

    def finish_loop(self, keys, run_id: str) -> None:
        """After a refinement run ends: parent instances still marked loop go
        back to unreviewed unless the user changed them meanwhile."""
        try:
            with _LOCK:
                data = self._load()
                changed = False
                for key in keys or []:
                    inst = self._resolve(data["instances"], key)
                    if inst is None:
                        continue
                    if inst.get("status") == "loop":
                        inst["status"] = "unreviewed"
                        inst["last_loop_run_id"] = str(run_id)
                        inst["status_updated"] = _now_iso()
                        changed = True
                if changed:
                    self._save(data)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] lineage finish_loop failed: {exc}")


_STORES: dict = {}
_STORES_LOCK = threading.Lock()


def get_store(runs_dir) -> LineageStore:
    key = str(Path(runs_dir).resolve())
    with _STORES_LOCK:
        st = _STORES.get(key)
        if st is None:
            st = LineageStore(runs_dir)
            _STORES[key] = st
        return st
