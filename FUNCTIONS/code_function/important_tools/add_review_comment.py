"""Standalone PR review line comment tool."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Literal

DiffSide = Literal["LEFT", "RIGHT"]
DEFAULT_COMMENTS_PATH = Path("pending_review_comments.json")


def _load_comments(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save_comments(path: Path, comments: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps(comments, indent=2), encoding="utf-8")


def add_review_comment(
    file: str,
    line: int,
    body: str,
    start_line: int | None = None,
    side: DiffSide = "RIGHT",
    comments_path: str | Path = DEFAULT_COMMENTS_PATH,
) -> dict[str, Any]:
    """Add a validated line comment to a local pending review store."""
    file = (file or "").strip()
    if not file:
        return {"added": False, "error": "file must not be empty"}
    if not isinstance(line, int) or line < 1:
        return {"added": False, "error": "line must be a positive integer"}
    if side not in {"LEFT", "RIGHT"}:
        return {"added": False, "error": f"Invalid side: {side}"}
    if start_line is not None and (not isinstance(start_line, int) or start_line < 1 or start_line > line):
        return {"added": False, "error": "start_line must be between 1 and line"}

    text = (body or "").strip()
    if not text:
        return {"added": False, "error": "comment body must not be empty"}

    comment_id = f"rc-{uuid.uuid4().hex[:10]}"
    entry = {
        "id": comment_id,
        "file": file,
        "start_line": start_line,
        "end_line": line,
        "side": side,
        "body": text,
        "created_at": time.time(),
    }
    path = Path(comments_path)
    comments = _load_comments(path)
    comments.append(entry)
    _save_comments(path, comments)
    return {
        "added": True,
        "comment_id": comment_id,
        "range": {"file": file, "start_line": start_line, "end_line": line, "side": side},
        "body": text,
    }
