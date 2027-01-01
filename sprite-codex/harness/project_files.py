# -*- coding: utf-8 -*-
"""Project home folder, folder browsing and JSON source discovery."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import parser

HARNESS_DIR = Path(__file__).resolve().parent
CONFIG_PATH = HARNESS_DIR / "harness_config.json"
LOCK = threading.RLock()
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "runs",
             "uploads", "fx_work", "hf-cache", "u2net-cache"}
MAX_FILES = 500


class ProjectError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _load():
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get_config():
    with LOCK:
        data = _load()
        home = data.get("project_home")
        home = home if isinstance(home, str) and home else None
        return {
            "project_home": home,
            "include_subfolders": data.get("include_subfolders", True) is not False,
            "exists": bool(home and Path(home).is_dir()),
        }


def set_config(body):
    with LOCK:
        data = _load()
        if not body or not any(k in body for k in ("project_home", "include_subfolders")):
            raise ProjectError("pass project_home or include_subfolders")
        if "project_home" in body:
            raw = body["project_home"]
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                data["project_home"] = None
            else:
                if not isinstance(raw, str):
                    raise ProjectError("project_home must be a folder path")
                raw = raw.strip()
                if len(raw) >= 2 and raw[0] == raw[-1] == '"':
                    raw = raw[1:-1].strip()
                if "\x00" in raw:
                    raise ProjectError("invalid folder path")
                p = Path(raw).expanduser()
                if not p.is_absolute():
                    raise ProjectError("enter an absolute folder path")
                try:
                    p = p.resolve()
                    ok = p.is_dir()
                except OSError:
                    ok = False
                if not ok:
                    raise ProjectError("folder not found")
                data["project_home"] = str(p)
        if "include_subfolders" in body:
            if not isinstance(body["include_subfolders"], bool):
                raise ProjectError("include_subfolders must be true or false")
            data["include_subfolders"] = body["include_subfolders"]
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".harness_config.", suffix=".tmp",
                                   dir=str(CONFIG_PATH.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, CONFIG_PATH)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return get_config()


def _inside(root: Path, p: Path) -> bool:
    try:
        return os.path.commonpath([os.path.normcase(str(root)), os.path.normcase(str(p))]) == os.path.normcase(str(root))
    except ValueError:
        return False


def resolve_file(rel: str) -> Path:
    cfg = get_config()
    if not cfg["project_home"]:
        raise ProjectError("choose a project home folder first", 409)
    root = Path(cfg["project_home"]).resolve()
    if not isinstance(rel, str) or not rel or "\x00" in rel or "\\" in rel or ":" in rel:
        raise ProjectError("file must be a relative JSON path inside the project folder")
    parts = rel.split("/")
    if rel.startswith("/") or any(x in ("", ".", "..") for x in parts):
        raise ProjectError("file must be a relative JSON path inside the project folder")
    p = (root / Path(*parts)).resolve()
    if not _inside(root, p):
        raise ProjectError("file is outside the project folder", 403)
    if p.suffix.lower() != ".json" or Path(rel).suffix.lower() != ".json":
        raise ProjectError("only .json files can be selected")
    if not p.is_file():
        raise ProjectError("file not found", 404)
    return p


def describe(root: Path, p: Path) -> dict:
    rel = p.relative_to(root).as_posix()
    out = {"name": p.name, "relative_path": rel, "path": str(p),
           "modified": None, "entry_count": 0, "valid": False, "error": None}
    try:
        resolved = p.resolve()
        if not _inside(root, resolved):
            out["error"] = "file points outside the project folder"
            return out
        if p.suffix.lower() != ".json" or resolved.suffix.lower() != ".json":
            out["error"] = "not a .json file"
            return out
        st = resolved.stat()
        out["modified"] = datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
        if st.st_size > 20 * 1024 * 1024:
            raise ValueError("file is larger than 20 MB")
        data = json.loads(resolved.read_text(encoding="utf-8-sig"))
        if not isinstance(data, (list, dict)):
            raise ValueError("JSON must be an array or an object containing entries")
        entries = parser.load_and_normalize(resolved)
        if not entries:
            raise ValueError("no sprite entries found")
        out.update(valid=True, entry_count=len(entries), path=str(resolved))
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        out["error"] = str(exc) or type(exc).__name__
    return out


def list_files():
    cfg = get_config()
    out = dict(cfg, files=[], truncated=False)
    if not cfg["project_home"]:
        return out
    root = Path(cfg["project_home"]).resolve()
    if not root.is_dir():
        out["error"] = "The saved project home folder no longer exists. Choose another folder."
        return out
    # Root, immediate subfolders (batches/), and one further level (worlds/*/concepts.json).
    max_depth = 2 if cfg["include_subfolders"] else 0
    found = []

    def walk(directory: Path, depth: int):
        try:
            children = sorted(directory.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            return
        for child in children:
            if len(found) >= MAX_FILES:
                out["truncated"] = True
                return
            try:
                resolved = child.resolve()
                inside = _inside(root, resolved)
                if child.is_dir():
                    name = child.name.lower()
                    if (depth < max_depth and inside and not name.startswith(".")
                            and name not in SKIP_DIRS and not child.is_symlink()):
                        walk(child, depth + 1)
                elif child.suffix.lower() == ".json":
                    # Never parse local configuration or credential files.
                    if child.name.lower() in {"harness_config.json", "webhook.json", "ntfy.json", "fx_settings.json"}:
                        continue
                    if child.is_file() or not inside:
                        found.append(child)
            except OSError:
                continue

    walk(root, 0)
    out["files"] = [describe(root, f) for f in found]
    out["files"].sort(key=lambda f: (not f["valid"], f["relative_path"].lower()))
    return out


def drives():
    if os.name == "nt":
        return [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if Path(f"{c}:\\").exists()]
    return ["/"]


def browse(raw: str = ""):
    if not raw:
        cfg = get_config()
        if cfg["exists"]:
            raw = cfg["project_home"]
        else:
            raw = str(Path.home())
    if "\x00" in raw:
        raise ProjectError("invalid folder path")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ProjectError("enter an absolute folder path")
    try:
        p = p.resolve()
        if not p.is_dir():
            raise ProjectError("folder not found", 404)
        folders = []
        for child in p.iterdir():
            try:
                if child.is_dir() and not child.name.startswith(".") and child.name not in {"$RECYCLE.BIN", "System Volume Information"}:
                    folders.append({"name": child.name, "path": str(child)})
            except OSError:
                continue
    except ProjectError:
        raise
    except OSError as exc:
        raise ProjectError(f"could not open folder: {exc.strerror or exc}")
    folders.sort(key=lambda f: f["name"].lower())
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else None,
            "folders": folders, "drives": drives()}
