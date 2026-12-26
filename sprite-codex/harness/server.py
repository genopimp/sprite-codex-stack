# -*- coding: utf-8 -*-
"""Local web UI server for the Sprite-Codex sprite QA harness.

stdlib http.server only, in the style of D:\\LLM\\monitor\\server.py.
Serves harness\\static\\index.html plus a small JSON API:

  GET  /api/health         -> {"status": "ok", ...}
  GET  /api/llm-health     -> ?target=local|monolith (or ?url=http(s)://...)
                              quick llama-server health probe
  GET  /api/runs           -> past + current runs (newest first)
  GET  /api/runs/<id>      -> run state, log tail, ranked results
  POST /api/start          -> {source, variants, size, rewrite?,
                               llm_target?: "local"|"monolith", llm_url?}
  POST /api/cancel         -> cancel the active run
  POST /api/upload         -> multipart file OR raw body + X-Filename
  GET  /api/sources        -> quick-picks + repo source files + uploads
  GET  /media/<run>/<path> -> safe sprite PNGs from runs/<run>/output/...
  GET  /api/pool?filter=   -> per-instance pool (active|loop|final|dropped|all)
  GET  /api/lineage/<base_id> -> whole family of instances grouped by generation
  POST /api/curation       -> {instance_id|short_id, status, user_note?}
  POST /api/refine         -> {instance_ids?, variants?, size?, llm_target?, llm_url?}

Path handling rejects ".." and absolute paths; nothing outside
harness\\runs (images) or harness\\static (assets) is ever served.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, parse_qs, urlparse

HARNESS_DIR = Path(__file__).resolve().parent
if str(HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(HARNESS_DIR))

import runner  # noqa: E402
import lineage  # noqa: E402
import comfy_backend  # noqa: E402

HOST = os.environ.get("HARNESS_HOST", "127.0.0.1")
PORT = int(os.environ.get("HARNESS_PORT", "8095"))

STATIC_DIR = HARNESS_DIR / "static"
UPLOADS_DIR = HARNESS_DIR / "uploads"
REPO_DIR = HARNESS_DIR.parent

QUICK_PICKS = ("archetypes.json", "tiers_test.json")
SOURCE_EXTS = (".json", ".jsonl", ".md", ".markdown", ".txt")
SAFE_IMAGE_EXTS = {".png"}
RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
LOG_TAIL_LINES = 200
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # description files are tiny; be generous


# ---------------------------------------------------------------- path safety
def safe_child(root: Path, rel: str):
    """Resolve rel under root; return None on traversal / absolute / weird.

    rel must be a plain relative path with no '..' parts, no drive letters,
    no backslashes, after percent-decoding.
    """
    rel = unquote(rel)
    if not rel or "\\" in rel or "\x00" in rel:
        return None
    if re.match(r"^[A-Za-z]:", rel) or rel.startswith(("/", "//")):
        return None
    parts = Path(rel).parts
    if any(p == ".." for p in parts):
        return None
    root_r = Path(root).resolve()
    try:
        p = (root_r / Path(*parts)).resolve()
        p.relative_to(root_r)
    except (ValueError, OSError):
        return None
    return p


# ---------------------------------------------------------------- helpers
def _read_json_body(handler: BaseHTTPRequestHandler):
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _parse_variants(value, default=2):
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = default
    return max(1, min(4, v))


def _parse_size(value, default=(64, 64)):
    if value is None:
        return default
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return int(value[0]), int(value[1])
        except (TypeError, ValueError):
            return default
    s = str(value).strip().lower().replace(" ", "")
    m = re.match(r"^(\d+)[x*,](\d+)$", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    if re.match(r"^\d+$", s):
        n = int(s)
        return n, n
    return default


def _safe_upload_name(name: str) -> str:
    name = Path(unquote(name or "")).name
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "upload"
    return name[:120]


def parse_multipart(body: bytes, content_type: str):
    """Minimal multipart/form-data parser. Returns [(filename, data), ...]."""
    m = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not m:
        return []
    boundary = m.group(1).encode("ascii", "replace")
    out = []
    for part in body.split(b"--" + boundary):
        part = part.strip(b"\r\n")
        if not part or part == b"--":
            continue
        head, _, data = part.partition(b"\r\n\r\n")
        fm = re.search(rb'name="[^"]*";\s*filename="([^"]*)"', head)
        if fm is None:
            fm = re.search(rb'filename="([^"]*)"', head)
        if fm is None:
            continue
        filename = fm.group(1).decode("utf-8", "replace")
        out.append((filename, data))
    return out


# ---------------------------------------------------------------- handler
def make_handler(manager, runs_dir: Path, static_dir: Path, uploads_dir: Path):
    runs_dir = Path(runs_dir)
    static_dir = Path(static_dir)
    uploads_dir = Path(uploads_dir)
    uploads_dir.mkdir(parents=True, exist_ok=True)

    class HarnessHandler(BaseHTTPRequestHandler):
        server_version = "SpriteCodexHarness/1.0"

        def log_message(self, fmt, *args):  # keep the console quiet
            pass

        # -- response helpers -------------------------------------------
        def _send_json(self, obj, status=200):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(self, status, message):
            self._send_json({"error": message}, status=status)

        def _send_file(self, path: Path, content_type=None):
            data = path.read_bytes()
            if content_type is None:
                content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        # -- GET ----------------------------------------------------------
        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path in ("/", "/index.html"):
                    index = static_dir / "index.html"
                    if not index.exists():
                        return self._send_error_json(404, "static/index.html missing")
                    return self._send_file(index, "text/html; charset=utf-8")
                if path == "/api/health":
                    return self._api_health()
                if path == "/api/comfy-health":
                    return self._api_comfy_health(parse_qs(parsed.query))
                if path == "/api/llm-health":
                    return self._api_llm_health(parse_qs(parsed.query))
                if path == "/api/runs":
                    return self._send_json({"runs": runner.list_runs(runs_dir)})
                if path.startswith("/api/runs/"):
                    return self._api_run(parsed.path[len("/api/runs/"):])
                if path == "/api/sources":
                    return self._api_sources()
                if path == "/api/pool":
                    return self._api_pool()
                if path.startswith("/api/lineage/"):
                    return self._api_lineage(path[len("/api/lineage/"):])
                if path.startswith("/media/"):
                    return self._api_media(parsed.path[len("/media/"):])
                if path.startswith("/static/"):
                    return self._api_static(parsed.path[len("/static/"):])
                return self._send_error_json(404, "not found")
            except BrokenPipeError:
                pass
            except Exception as exc:  # noqa: BLE001 - never kill the server
                try:
                    self._send_error_json(500, f"internal error: {exc}")
                except Exception:  # noqa: BLE001
                    pass

        def _api_health(self):
            self._send_json({
                "status": "ok",
                "service": "sprite-codex-harness",
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "run_active": bool(getattr(manager, "busy", lambda: False)()),
                "runs_dir": str(runs_dir),
            })

        def _api_comfy_health(self, query: dict):
            url = (query.get("url") or [None])[0] or comfy_backend.DEFAULT_COMFY_URL
            try:
                info = comfy_backend.check_comfy_health(url)
            except Exception as exc:  # noqa: BLE001
                info = {"ok": False, "status": "offline", "version": None,
                        "gpu": None, "url": url, "message": f"health check failed: {exc}"}
            info["generator"] = comfy_backend.GENERATOR_COMFY
            self._send_json(info)

        def _api_llm_health(self, query: dict):
            target = (query.get("target") or [None])[0]
            url = (query.get("url") or [None])[0]
            try:
                info = runner.check_llm_health(target, url, timeout=3.0)
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            info["targets"] = dict(runner.LLM_TARGETS)
            info["default_target"] = runner.DEFAULT_LLM_TARGET
            self._send_json(info)

        def _api_run(self, run_id: str):
            run_id = unquote(run_id).strip()
            if not RUN_ID_RE.match(run_id):
                return self._send_error_json(400, "invalid run id")
            run_dir = safe_child(runs_dir, run_id)
            if run_dir is None or not run_dir.is_dir():
                return self._send_error_json(404, f"unknown run '{run_id}'")
            state = {}
            sp = run_dir / "state.json"
            if sp.exists():
                try:
                    state = json.loads(sp.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    state = {}
            results = []
            rp = run_dir / "results.json"
            if rp.exists():
                try:
                    loaded = json.loads(rp.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        results = loaded
                except (json.JSONDecodeError, OSError):
                    results = []
            log_tail = list(state.get("log", []))[-LOG_TAIL_LINES:]
            # merge live in-memory state when this is the active run
            active = bool(getattr(manager, "busy", lambda: False)())
            try:
                live = getattr(manager, "state", None)
                if active and isinstance(live, dict) and live.get("run_id") == run_id:
                    merged = dict(state)
                    merged.update({k: v for k, v in live.items() if k != "log"})
                    state = merged
                    log_tail = list(getattr(manager, "_log", log_tail))[-LOG_TAIL_LINES:]
            except Exception:  # noqa: BLE001
                pass
            self._send_json({
                "run_id": run_id,
                "active": active and state.get("run_id") == run_id,
                "state": state,
                "log_tail": log_tail,
                "results": results,
            })

        def _store(self):
            return lineage.get_store(runs_dir)

        def _api_pool(self):
            query = parse_qs(urlparse(self.path).query)
            flt = (query.get("filter") or [None])[0]
            if flt and str(flt).lower() not in ("active", "loop", "final", "dropped",
                                                "unreviewed", "all"):
                return self._send_error_json(
                    400, "filter must be one of active, loop, final, dropped, all")
            pool = self._store().get_pool(backfill=True, filter=flt)
            pool["run_active"] = bool(getattr(manager, "busy", lambda: False)())
            self._send_json(pool)

        def _api_lineage(self, key: str):
            key = unquote(key).strip().strip("/")
            if not key or ".." in key or chr(92) in key or key.count("/") > 1:
                return self._send_error_json(400, "invalid sprite id")
            data = self._store().get_lineage(key)
            if data is None:
                return self._send_error_json(404, f"unknown sprite family '{key}'")
            self._send_json(data)

        def _api_curation(self):
            body = _read_json_body(self)
            store = self._store()
            try:
                store.backfill()
                target = store.resolve_curation_target(
                    instance_id=body.get("instance_id"),
                    short_id=body.get("short_id"),
                    base_id=body.get("base_id"),
                    legacy_id=body.get("id"),
                    run_id=body.get("run_id"),
                    variant=body.get("variant"))
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            except KeyError as exc:
                return self._send_error_json(404, f"unknown sprite instance {exc}")
            status = body.get("status")
            try:
                if status in (None, "") and "user_note" in body:
                    inst = store.set_note(target, body.get("user_note") or "")
                else:
                    inst = store.set_status(target, status, user_note=body.get("user_note"))
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            except KeyError:
                return self._send_error_json(404, f"unknown sprite instance '{target}'")
            pool = store.get_pool(backfill=False)
            self._send_json({"ok": True, "instance": inst, "sprite": inst,
                             "counts": pool["counts"],
                             "family_counts": pool["family_counts"]})

        def _api_refine(self):
            if getattr(manager, "busy", lambda: False)():
                return self._send_error_json(409, "a run is already active")
            body = _read_json_body(self)
            instance_ids = body.get("instance_ids")
            if instance_ids is None:
                instance_ids = body.get("short_ids")
            if instance_ids is None:
                instance_ids = body.get("sprite_ids")
            if instance_ids is not None and not isinstance(instance_ids, list):
                return self._send_error_json(400, "instance_ids must be a list")
            variants = _parse_variants(body.get("variants"), 2)
            size = _parse_size(body.get("size"), (64, 64))
            try:
                llm_target, llm_url = runner.resolve_llm(
                    body.get("llm_target", runner.DEFAULT_LLM_TARGET), body.get("llm_url"))
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            try:
                generator = comfy_backend.normalize_generator(body.get("generator"))
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            start_ref = getattr(manager, "start_refinement", None)
            if start_ref is None:
                return self._send_error_json(501, "refinement not supported")
            try:
                run_id = start_ref(sprite_ids=instance_ids, variants=variants, size=size,
                                   llm_target=llm_target, llm_url=llm_url,
                                   generator=generator)
            except RuntimeError as exc:
                return self._send_error_json(409, str(exc))
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            except Exception as exc:  # noqa: BLE001
                return self._send_error_json(500, f"refine failed: {exc}")
            count = None
            loop_instances = None
            try:
                st = getattr(manager, "state", {}) or {}
                count = st.get("loop_count")
                loop_instances = st.get("loop_instances")
            except Exception:  # noqa: BLE001
                pass
            self._send_json({"ok": True, "run_id": run_id, "count": count,
                             "instances": loop_instances,
                             "variants": variants, "size": list(size),
                             "llm_target": llm_target, "llm_url": llm_url,
                             "generator": generator})

        def _api_sources(self):
            sources = []
            for name in QUICK_PICKS:
                p = REPO_DIR / name
                if p.exists():
                    sources.append({"name": name, "path": str(p),
                                    "kind": "repo", "quick_pick": True,
                                    "size": p.stat().st_size})
            try:
                for p in sorted(REPO_DIR.iterdir()):
                    if (p.is_file() and p.suffix.lower() in SOURCE_EXTS
                            and p.name not in QUICK_PICKS):
                        sources.append({"name": p.name, "path": str(p),
                                        "kind": "repo", "quick_pick": False,
                                        "size": p.stat().st_size})
            except OSError:
                pass
            if uploads_dir.exists():
                for p in sorted(uploads_dir.iterdir(), reverse=True):
                    if p.is_file() and p.suffix.lower() in SOURCE_EXTS:
                        sources.append({"name": p.name, "path": str(p),
                                        "kind": "upload", "quick_pick": False,
                                        "size": p.stat().st_size})
            self._send_json({"sources": sources})

        def _api_media(self, rel: str):
            rel = unquote(rel)
            parts = rel.split("/", 1)
            if len(parts) != 2 or not RUN_ID_RE.match(parts[0]):
                return self._send_error_json(400, "invalid media path")
            run_id, rest = parts
            out_root = runs_dir / run_id / "output"
            p = safe_child(out_root, rest)
            if p is None or p.suffix.lower() not in SAFE_IMAGE_EXTS or not p.is_file():
                return self._send_error_json(404, "image not found")
            return self._send_file(p, "image/png")

        def _api_static(self, rel: str):
            p = safe_child(static_dir, rel)
            if p is None or not p.is_file():
                return self._send_error_json(404, "asset not found")
            return self._send_file(p)

        # -- POST ---------------------------------------------------------
        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path in ("/api/start", "/api/runs"):
                    return self._api_start()
                if path == "/api/cancel":
                    return self._api_cancel()
                if path == "/api/upload":
                    return self._api_upload()
                if path == "/api/curation":
                    return self._api_curation()
                if path == "/api/refine":
                    return self._api_refine()
                return self._send_error_json(404, "not found")
            except BrokenPipeError:
                pass
            except Exception as exc:  # noqa: BLE001
                try:
                    self._send_error_json(500, f"internal error: {exc}")
                except Exception:  # noqa: BLE001
                    pass

        def _resolve_source(self, raw: str):
            """Accept a local absolute path OR a previously uploaded file."""
            raw = (raw or "").strip()
            if not raw:
                return None
            p = Path(unquote(raw))
            if p.is_absolute() and p.exists() and p.is_file():
                return p
            # treat as a filename inside uploads/
            name = _safe_upload_name(str(p))
            cand = safe_child(uploads_dir, name)
            if cand is not None and cand.is_file():
                return cand
            # last resort: an existing relative path from the repo root
            repo_cand = safe_child(REPO_DIR, raw)
            if repo_cand is not None and repo_cand.is_file():
                return repo_cand
            return None

        def _api_start(self):
            if getattr(manager, "busy", lambda: False)():
                return self._send_error_json(409, "a run is already active")
            body = _read_json_body(self)
            source = self._resolve_source(str(body.get("source") or ""))
            if source is None:
                return self._send_error_json(
                    400, "source file not found (pass an absolute path or an uploaded file name)")
            variants = _parse_variants(body.get("variants"), 2)
            size = _parse_size(body.get("size"), (64, 64))
            rewrite = bool(body.get("rewrite", True))
            llm_target = body.get("llm_target", runner.DEFAULT_LLM_TARGET)
            llm_url = body.get("llm_url")
            try:
                llm_target, llm_url = runner.resolve_llm(llm_target, llm_url)
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            try:
                generator = comfy_backend.normalize_generator(body.get("generator"))
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            try:
                run_id = manager.start(str(source), variants=variants,
                                       size=size, rewrite=rewrite,
                                       llm_target=llm_target, llm_url=llm_url,
                                       generator=generator)
            except RuntimeError as exc:
                return self._send_error_json(409, str(exc))
            except Exception as exc:  # noqa: BLE001
                return self._send_error_json(500, f"start failed: {exc}")
            self._send_json({"ok": True, "run_id": run_id,
                             "source": str(source), "variants": variants,
                             "size": list(size), "rewrite": rewrite,
                             "llm_target": llm_target, "llm_url": llm_url,
                             "generator": generator})

        def _api_cancel(self):
            try:
                cancelled = bool(manager.cancel())
            except Exception as exc:  # noqa: BLE001
                return self._send_error_json(500, f"cancel failed: {exc}")
            self._send_json({"ok": True, "cancelled": cancelled})

        def _api_upload(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return self._send_error_json(400, "empty upload")
            if length > MAX_UPLOAD_BYTES:
                return self._send_error_json(413, "upload too large")
            body = self.rfile.read(length)
            ctype = self.headers.get("Content-Type") or ""
            saved = None
            if ctype.lower().startswith("multipart/form-data"):
                parts = parse_multipart(body, ctype)
                for filename, data in parts:
                    name = _safe_upload_name(filename)
                    dest = safe_child(uploads_dir, name)
                    if dest is None:
                        continue
                    dest.write_bytes(data)
                    saved = (dest, len(data))
                    break
            if saved is None:
                # raw body intake: filename from X-Filename / query / generated
                name = (self.headers.get("X-Filename")
                        or (parse_qs(urlparse(self.path).query).get("name") or [""])[0]
                        or f"upload_{time.strftime('%Y%m%d_%H%M%S')}.txt")
                name = _safe_upload_name(name)
                if not Path(name).suffix:
                    name += ".txt"
                dest = safe_child(uploads_dir, name)
                if dest is None:
                    return self._send_error_json(400, "invalid filename")
                dest.write_bytes(body)
                saved = (dest, len(body))
            dest, size = saved
            self._send_json({"ok": True, "filename": dest.name,
                             "path": str(dest), "size": size})

    return HarnessHandler


def make_server(host=HOST, port=PORT, runs_dir=None, manager=None,
                static_dir=None, uploads_dir=None):
    """Build (but do not serve) the harness HTTP server. Port 0 = ephemeral."""
    manager = manager if manager is not None else runner.MANAGER
    runs_dir = Path(runs_dir) if runs_dir is not None else Path(manager.runs_dir)
    static_dir = Path(static_dir) if static_dir is not None else STATIC_DIR
    uploads_dir = Path(uploads_dir) if uploads_dir is not None else UPLOADS_DIR
    handler = make_handler(manager, runs_dir, static_dir, uploads_dir)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd


def main(argv=None):
    ap = argparse.ArgumentParser(description="Sprite-Codex harness UI server")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--runs-dir", default=None,
                    help="override the runs directory (tests)")
    args = ap.parse_args(argv)
    runs_dir = Path(args.runs_dir) if args.runs_dir else None
    httpd = make_server(host=args.host, port=args.port, runs_dir=runs_dir)
    host, port = httpd.server_address[:2]
    print(f"Sprite-Codex harness UI on http://{host}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
