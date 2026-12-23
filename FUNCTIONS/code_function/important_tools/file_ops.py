"""Standalone production filesystem tools for coding agents.

Zero external dependencies. Every operation checks path safety against an optional
`root` directory so the agent cannot accidentally escape its workspace.
"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path
from typing import Any


def _resolve_safe(path_str: str, root: str | Path | None = None) -> tuple[Path | None, str | None]:
    if not path_str or not path_str.strip():
        return None, "path must not be empty"
    target = Path(path_str).resolve()
    if root is not None:
        base = Path(root).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return None, f"Access denied: {target} is outside allowed root {base}"
    return target, None


def read_file(
    path: str,
    start_line: int = 1,
    end_line: int | None = None,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Read a text file with line numbers."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    if not target.exists() or not target.is_file():
        return {"success": False, "error": f"File not found: {target}"}
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"success": False, "error": str(exc)}

    s = max(1, start_line)
    e = len(lines) if end_line is None else min(len(lines), end_line)
    numbered = [f"{i}: {lines[i - 1]}" for i in range(s, e + 1)]
    return {
        "success": True,
        "path": str(target),
        "total_lines": len(lines),
        "content": "\n".join(numbered),
    }


def write_file(
    path: str,
    content: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Create or overwrite a file safely (creates parent directories automatically)."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"success": True, "path": str(target), "bytes_written": len(content.encode("utf-8"))}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


def append_file(
    path: str,
    content: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Append text to the end of a file (creates the file if it does not exist)."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(content)
        return {"success": True, "path": str(target), "bytes_appended": len(content.encode("utf-8"))}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


def patch_file(
    path: str,
    old_text: str,
    new_text: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Replace an exact unique snippet in a file (safer than full overwrite)."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    if not target.exists():
        return {"success": False, "error": f"File not found: {target}"}
    try:
        content = target.read_text(encoding="utf-8")
    except OSError as exc:
        return {"success": False, "error": str(exc)}

    count = content.count(old_text)
    if count == 0:
        return {"success": False, "error": "old_text not found in file"}
    if count > 1:
        return {"success": False, "error": f"old_text matched {count} times; provide more context"}

    updated = content.replace(old_text, new_text, 1)
    target.write_text(updated, encoding="utf-8")
    return {"success": True, "path": str(target), "replacements": 1}


def delete_file(
    path: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Delete a file safely."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    if not target.exists():
        return {"success": False, "error": f"File not found: {target}"}
    if target.is_dir():
        return {"success": False, "error": f"Path is a directory, not a file: {target}"}
    try:
        target.unlink()
        return {"success": True, "deleted": str(target)}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


def move_file(
    src: str,
    dst: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Move or rename a file or directory safely."""
    src_path, err1 = _resolve_safe(src, root)
    dst_path, err2 = _resolve_safe(dst, root)
    if err1 or src_path is None:
        return {"success": False, "error": err1}
    if err2 or dst_path is None:
        return {"success": False, "error": err2}
    if not src_path.exists():
        return {"success": False, "error": f"Source not found: {src_path}"}
    try:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_path), str(dst_path))
        return {"success": True, "src": str(src_path), "dst": str(dst_path)}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


def copy_file(
    src: str,
    dst: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Copy a file to a new destination safely."""
    src_path, err1 = _resolve_safe(src, root)
    dst_path, err2 = _resolve_safe(dst, root)
    if err1 or src_path is None:
        return {"success": False, "error": err1}
    if err2 or dst_path is None:
        return {"success": False, "error": err2}
    if not src_path.exists() or not src_path.is_file():
        return {"success": False, "error": f"Source file not found: {src_path}"}
    try:
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_path, dst_path)
        return {"success": True, "src": str(src_path), "dst": str(dst_path)}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


def make_dir(
    path: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Create a directory (including any missing parent directories)."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    try:
        target.mkdir(parents=True, exist_ok=True)
        return {"success": True, "path": str(target)}
    except OSError as exc:
        return {"success": False, "error": str(exc)}


def list_files(
    directory: str = ".",
    recursive: bool = False,
    pattern: str = "*",
    max_entries: int = 200,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """List files and folders inside a directory."""
    target, err = _resolve_safe(directory, root)
    if err or target is None:
        return {"success": False, "error": err}
    if not target.exists() or not target.is_dir():
        return {"success": False, "error": f"Directory not found: {target}"}

    iterator = target.rglob(pattern) if recursive else target.glob(pattern)
    entries: list[dict[str, Any]] = []
    truncated = False
    for item in iterator:
        if any(part in {".git", "__pycache__", "node_modules", ".venv"} for part in item.parts):
            continue
        entries.append({
            "name": item.name,
            "path": str(item),
            "type": "dir" if item.is_dir() else "file",
            "size_bytes": item.stat().st_size if item.is_file() else None,
        })
        if len(entries) >= max_entries:
            truncated = True
            break
    return {"success": True, "directory": str(target), "entries": entries, "truncated": truncated}


def file_info(
    path: str,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """Return metadata for a file or directory (size, type, modified time)."""
    target, err = _resolve_safe(path, root)
    if err or target is None:
        return {"success": False, "error": err}
    if not target.exists():
        return {"success": False, "error": f"Path not found: {target}"}
    stat = target.stat()
    return {
        "success": True,
        "path": str(target),
        "type": "dir" if target.is_dir() else "file",
        "size_bytes": stat.st_size,
        "modified_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime)),
    }


def search_code(
    pattern: str,
    directory: str = ".",
    max_results: int = 50,
    file_glob: str = "*",
) -> dict[str, Any]:
    """Search for a regex pattern across files in a directory."""
    base = Path(directory).resolve()
    if not base.exists() or not base.is_dir():
        return {"success": False, "error": f"Directory not found: {base}"}
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        return {"success": False, "error": f"Invalid regex: {exc}"}

    matches: list[dict[str, Any]] = []
    for fpath in base.rglob(file_glob):
        if not fpath.is_file():
            continue
        if any(part in {".git", "__pycache__", "node_modules", ".venv"} for part in fpath.parts):
            continue
        try:
            for idx, line in enumerate(fpath.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if regex.search(line):
                    matches.append({"file": str(fpath), "line": idx, "text": line.strip()[:200]})
                    if len(matches) >= max_results:
                        return {"success": True, "matches": matches, "truncated": True}
        except OSError:
            continue
    return {"success": True, "matches": matches, "truncated": False}
