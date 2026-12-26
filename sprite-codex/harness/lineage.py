# -*- coding: utf-8 -*-
"""Persistent sprite pool curation + generation lineage for the harness.

Backed by `<runs_dir>/pool.json` (written with runner.write_json_atomic so
it is safe on Windows). Keyed by logical sprite id (e.g. `mycelial_cantor`).

Every scored (run_id, variant) result is stored as one generation record.
Normal batch runs are Gen 1; a refinement loop produces Gen parent+1 and
links back to the exact (run_id, variant) it was refined from.

Curation status per sprite: unreviewed | loop | final | dropped.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from datetime import datetime
from pathlib import Path

STATUSES = ("unreviewed", "loop", "final", "dropped")
POOL_FILE = "pool.json"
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
    s = rec.get("scores") if isinstance(rec, dict) else None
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


class LineageStore:
    """Thread-safe pool/lineage store rooted at one runs directory."""

    def __init__(self, runs_dir):
        self.runs_dir = Path(runs_dir)
        self.path = self.runs_dir / POOL_FILE

    # ------------------------------------------------------------ io
    def _load(self) -> dict:
        data = None
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                data = None
        if not isinstance(data, dict):
            data = {}
        if not isinstance(data.get("sprites"), dict):
            data["sprites"] = {}
        data.setdefault("version", 1)
        return data

    def _save(self, data: dict) -> None:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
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
        """Ingest results.json of every run not fully ingested yet.
        Returns the number of generation records added/updated."""
        with _LOCK:
            data = self._load()
            changed = 0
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
                        prev.get("mtime") == mtime and prev.get("n") == len(results):
                    continue
                entries = self._read_json(d / "entries.json", [])
                changed += self._ingest_results(data, d.name, results, entries, state)
                marker[d.name] = {"complete": bool(terminal), "mtime": mtime,
                                  "n": len(results)}
                changed += 1
            if changed:
                self._save(data)
            return changed

    # ------------------------------------------------------------ ingest
    def _entry_meta(self, entries, sprite_id: str) -> dict:
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, dict) and str(e.get("id")) == sprite_id:
                    return e
        return {}

    def _ingest_results(self, data: dict, run_id: str, results: list,
                        entries, state: dict) -> int:
        n = 0
        ts_default = None
        if isinstance(state, dict):
            ts_default = state.get("created")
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
        sid = str(rec["id"])
        variant = _int(rec.get("variant"), 0)
        run_id = str(rec.get("run_id") or run_id)
        sprites = data["sprites"]
        sp = sprites.get(sid)
        if not isinstance(sp, dict):
            sp = {
                "id": sid,
                "name": rec.get("name") or sid,
                "category": rec.get("category") or "item",
                "description": rec.get("description") or "",
                "status": "unreviewed",
                "user_note": "",
                "selected_variant": None,
                "generations": [],
            }
            sprites[sid] = sp
        if not isinstance(sp.get("generations"), list):
            sp["generations"] = []
        if rec.get("name"):
            sp["name"] = rec["name"]
        if rec.get("category"):
            sp["category"] = rec["category"]
        if rec.get("description") and not sp.get("description"):
            sp["description"] = rec["description"]

        gen = _int(rec.get("generation"), None)
        if gen is None:
            gen = _int(meta.get("generation"), None)
        parent_gen = rec.get("parent_gen", meta.get("parent_gen"))
        parent_run = rec.get("parent_run_id", meta.get("parent_run_id"))
        parent_var = rec.get("parent_variant", meta.get("parent_variant"))
        if gen is None:
            gen = (_int(parent_gen, 0) + 1) if parent_gen is not None else 1
        gen = max(1, gen)

        existing = None
        for g in sp["generations"]:
            if isinstance(g, dict) and str(g.get("run_id")) == run_id and \
                    _int(g.get("variant"), 0) == variant:
                existing = g
                break
        new = {
            "gen": gen,
            "run_id": run_id,
            "variant": variant,
            "image": rec.get("image"),
            "banded_image": rec.get("banded_image"),
            "sdxl_prompt": rec.get("sdxl_prompt") or meta.get("sdxl_prompt") or "",
            "scores": rec.get("scores") if isinstance(rec.get("scores"), dict) else None,
            "error": rec.get("error"),
            "parent_gen": _int(parent_gen, None) if parent_gen is not None else None,
            "parent_run_id": str(parent_run) if parent_run else None,
            "parent_variant": _int(parent_var, None) if parent_var is not None else None,
            "refinement_note": rec.get("refinement_note", meta.get("refinement_note")),
            "user_note": rec.get("user_note", meta.get("user_note")) or None,
            "timestamp": (existing or {}).get("timestamp") or ts_default or _now_iso(),
        }
        generator = rec.get("generator") or meta.get("generator")
        if generator:
            new["generator"] = str(generator)
        elif existing is not None and existing.get("generator"):
            new["generator"] = existing.get("generator")
        if existing is None:
            sp["generations"].append(new)
            return True
        changed = False
        for k, v in new.items():
            if k == "timestamp":
                continue
            if existing.get(k) != v:
                existing[k] = v
                changed = True
        return changed

    def record_result(self, run_id: str, rec: dict, entry: dict | None = None) -> None:
        """Record/refresh one scored result as a generation. Never raises."""
        try:
            if not isinstance(rec, dict) or not rec.get("id"):
                return
            with _LOCK:
                data = self._load()
                self._upsert(data, str(run_id), rec, entry or {})
                self._save(data)
        except Exception as exc:  # noqa: BLE001 - lineage must never break a run
            print(f"[warn] lineage record failed: {exc}")

    # ------------------------------------------------------------ derived
    @staticmethod
    def _find_gen(sp: dict, run_id, variant):
        for g in sp.get("generations") or []:
            if str(g.get("run_id")) == str(run_id) and \
                    _int(g.get("variant"), 0) == _int(variant, 0):
                return g
        return None

    def _parent_of(self, sp: dict, g: dict):
        if g.get("parent_run_id"):
            p = self._find_gen(sp, g["parent_run_id"], g.get("parent_variant"))
            if p is not None and p is not g:
                return p
        pg = g.get("parent_gen")
        if pg is None and _int(g.get("gen"), 1) > 1:
            pg = _int(g.get("gen"), 1) - 1
        if pg is None:
            return None
        cands = [x for x in sp.get("generations") or []
                 if _int(x.get("gen"), 1) == _int(pg) and x is not g]
        return self._best(cands)

    @staticmethod
    def _best(cands: list):
        if not cands:
            return None
        scored = [c for c in cands if _overall(c) is not None]
        if scored:
            return max(scored, key=lambda c: (_overall(c), str(c.get("run_id")),
                                             -_int(c.get("variant"), 0)))
        return sorted(cands, key=lambda c: (str(c.get("run_id")), _int(c.get("variant"), 0)))[0]

    @staticmethod
    def _order_key(g: dict):
        return (_int(g.get("gen"), 1), str(g.get("run_id")), _int(g.get("variant"), 0))

    def _decorate(self, sp: dict) -> dict:
        out = copy.deepcopy(sp)
        gens = [g for g in out.get("generations") or [] if isinstance(g, dict)]
        gens.sort(key=self._order_key)
        for g in gens:
            parent = self._parent_of(out, g)
            cur, prev = _overall(g), (_overall(parent) if parent else None)
            g["score_delta"] = round(cur - prev, 2) if cur is not None and prev is not None else None
            if parent is not None and not g.get("parent_run_id"):
                g["parent_run_id"] = parent.get("run_id")
                g["parent_variant"] = parent.get("variant")
                g["parent_gen"] = parent.get("gen")
        out["generations"] = gens
        latest_gen = max((_int(g.get("gen"), 1) for g in gens), default=0)
        latest_cands = [g for g in gens if _int(g.get("gen"), 1) == latest_gen]
        latest = None
        if latest_cands:
            newest_run = max(str(g.get("run_id")) for g in latest_cands)
            latest = self._best([g for g in latest_cands if str(g.get("run_id")) == newest_run])
        best = self._best(gens)
        out["latest"] = latest
        out["latest_gen"] = latest_gen or None
        out["best"] = best
        out["best_gen"] = best.get("gen") if best else None
        sel = out.get("selected_variant")
        selected = None
        if isinstance(sel, dict):
            selected = self._find_gen(out, sel.get("run_id"), sel.get("variant"))
        out["selected"] = selected
        ref = selected or latest
        out["score_delta"] = ref.get("score_delta") if ref else None
        out["ready_to_review"] = bool(
            out.get("status", "unreviewed") == "unreviewed" and latest_gen >= 2)
        out["n_generations"] = len({_int(g.get("gen"), 1) for g in gens})
        return out

    # ------------------------------------------------------------ public reads
    def get_pool(self, backfill: bool = True) -> dict:
        if backfill:
            self.backfill()
        with _LOCK:
            data = self._load()
            sprites = []
            counts = {"active": 0, "loop": 0, "final": 0, "dropped": 0,
                      "unreviewed": 0, "total": 0}
            for sid in sorted(data["sprites"]):
                sp = data["sprites"][sid]
                if not isinstance(sp, dict):
                    continue
                d = self._decorate(sp)
                st = d.get("status") or "unreviewed"
                counts["total"] += 1
                counts[st] = counts.get(st, 0) + 1
                if st != "dropped":
                    counts["active"] += 1
                sprites.append(d)
            return {"sprites": sprites, "counts": counts,
                    "updated": data.get("updated")}

    def get_sprite(self, sprite_id: str):
        with _LOCK:
            data = self._load()
            sp = data["sprites"].get(str(sprite_id))
            return self._decorate(sp) if isinstance(sp, dict) else None

    def get_lineage(self, sprite_id: str) -> dict | None:
        """Ordered chain Gen 1 -> Gen 2 -> ... following parent links back
        from the selected (or latest) variant, plus every generation record."""
        self.backfill()
        with _LOCK:
            data = self._load()
            sp = data["sprites"].get(str(sprite_id))
            if not isinstance(sp, dict):
                return None
            d = self._decorate(sp)
            # Walk back from the newest generation so the full history
            # Gen 1 -> ... -> Gen N is returned even if an older variant
            # is currently selected.
            tip = d.get("latest") or d.get("selected")
            chain = []
            seen = set()
            cur = tip
            while cur is not None:
                key = (str(cur.get("run_id")), _int(cur.get("variant"), 0))
                if key in seen:
                    break
                seen.add(key)
                chain.append(cur)
                if _int(cur.get("gen"), 1) <= 1 and not cur.get("parent_run_id"):
                    break
                cur = self._parent_of(d, cur)
            chain.reverse()
            return {
                "id": d["id"], "name": d.get("name"), "status": d.get("status"),
                "user_note": d.get("user_note", ""),
                "selected_variant": d.get("selected_variant"),
                "chain": chain,
                "generations": d["generations"],
                "latest_gen": d.get("latest_gen"),
                "best_gen": d.get("best_gen"),
            }

    # ------------------------------------------------------------ curation
    def set_status(self, sprite_id: str, status: str, run_id=None, variant=None,
                   user_note=None) -> dict:
        status = str(status or "").strip().lower()
        if status not in STATUSES:
            raise ValueError(f"invalid status '{status}' (use loop, final, dropped or unreviewed)")
        sid = str(sprite_id or "").strip()
        if not sid:
            raise ValueError("sprite id is required")
        self.backfill()
        with _LOCK:
            data = self._load()
            sp = data["sprites"].get(sid)
            if not isinstance(sp, dict):
                raise KeyError(sid)
            sp["status"] = status
            if run_id:
                sp["selected_variant"] = {"run_id": str(run_id),
                                          "variant": _int(variant, 0)}
            if user_note is not None:
                sp["user_note"] = str(user_note)[:2000]
            sp["status_updated"] = _now_iso()
            self._save(data)
            return self._decorate(sp)

    def set_note(self, sprite_id: str, user_note: str) -> dict:
        """Save the optional guidance note without changing status."""
        sid = str(sprite_id or "").strip()
        if not sid:
            raise ValueError("sprite id is required")
        with _LOCK:
            data = self._load()
            sp = data["sprites"].get(sid)
            if not isinstance(sp, dict):
                raise KeyError(sid)
            sp["user_note"] = str(user_note or "")[:2000]
            self._save(data)
            return self._decorate(sp)

    # ------------------------------------------------------------ loop input
    def loop_candidates(self, sprite_ids=None) -> list:
        """Sprites to refine. Default: every status == loop. Explicit ids:
        those sprites, except ones marked final or dropped."""
        self.backfill()
        with _LOCK:
            data = self._load()
            sprites = data["sprites"]
            picked = []
            if sprite_ids:
                for sid in sprite_ids:
                    sp = sprites.get(str(sid))
                    if isinstance(sp, dict) and sp.get("status") not in ("final", "dropped"):
                        picked.append(sp)
            else:
                for sid in sorted(sprites):
                    sp = sprites[sid]
                    if isinstance(sp, dict) and sp.get("status") == "loop":
                        picked.append(sp)
            entries = []
            for sp in picked:
                d = self._decorate(sp)
                parent = d.get("selected") or d.get("best") or d.get("latest")
                if parent is None:
                    continue
                pgen = _int(parent.get("gen"), 1)
                cat = d.get("category") or "item"
                entries.append({
                    "id": d["id"],
                    "name": d.get("name") or d["id"],
                    "category": cat,
                    "slot": cat,
                    "description": d.get("description") or parent.get("sdxl_prompt") or "",
                    "sdxl_prompt": parent.get("sdxl_prompt") or d.get("description") or "",
                    "previous_prompt": parent.get("sdxl_prompt") or "",
                    "previous_qa": parent.get("scores") or {},
                    "previous_error": parent.get("error"),
                    "user_note": d.get("user_note") or "",
                    "parent_gen": pgen,
                    "parent_run_id": parent.get("run_id"),
                    "parent_variant": _int(parent.get("variant"), 0),
                    "generation": pgen + 1,
                })
            return entries

    def finish_loop(self, sprite_ids, run_id: str) -> None:
        """After a refinement run ends: sprites still marked loop go back to
        unreviewed (ready to review) unless the user changed them meanwhile."""
        try:
            with _LOCK:
                data = self._load()
                changed = False
                for sid in sprite_ids:
                    sp = data["sprites"].get(str(sid))
                    if isinstance(sp, dict) and sp.get("status") == "loop":
                        sp["status"] = "unreviewed"
                        sp["last_loop_run_id"] = str(run_id)
                        sp["status_updated"] = _now_iso()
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
