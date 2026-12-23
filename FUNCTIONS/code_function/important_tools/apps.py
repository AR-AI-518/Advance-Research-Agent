"""Standalone HTML app preview and publish tools."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

APPS_ROOT = Path("published_apps")


def _validate_html_bundle(bundle_path: str) -> tuple[Path | None, str | None]:
    path = Path((bundle_path or "").strip())
    if path.suffix.lower() != ".html":
        return None, "bundle_path must be a built .html file"
    if not path.exists():
        return None, f"File not found: {path}"
    try:
        path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, "The bundle must be UTF-8 HTML"
    return path, None


def preview_app(bundle_path: str, app_name: str | None = None) -> dict[str, Any]:
    path, err = _validate_html_bundle(bundle_path)
    if err or path is None:
        return {"success": False, "error": err}
    name = app_name or path.stem
    dest_dir = APPS_ROOT / "previews" / name
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "index.html"
    shutil.copy2(path, dest)
    return {"success": True, "previewing": True, "app": name, "preview_path": str(dest)}


def publish_app(bundle_path: str, app_name: str | None = None) -> dict[str, Any]:
    path, err = _validate_html_bundle(bundle_path)
    if err or path is None:
        return {"success": False, "error": err}
    name = app_name or path.stem
    dest_dir = APPS_ROOT / "releases" / name
    dest_dir.mkdir(parents=True, exist_ok=True)
    meta_file = dest_dir / "meta.json"
    version = 1
    if meta_file.exists():
        try:
            version = json.loads(meta_file.read_text(encoding="utf-8")).get("version", 0) + 1
        except (OSError, json.JSONDecodeError):
            version = 1
    dest = dest_dir / f"v{version}.html"
    shutil.copy2(path, dest)
    meta_file.write_text(
        json.dumps({"app": name, "version": version, "published_at": time.time()}, indent=2),
        encoding="utf-8",
    )
    return {"success": True, "app": name, "number": version, "installed": True, "path": str(dest)}
