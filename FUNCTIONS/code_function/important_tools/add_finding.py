"""Standalone code review finding tool."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Literal

Severity = Literal["low", "medium", "high", "critical"]
Confidence = Literal["low", "medium", "high"]
DiffSide = Literal["LEFT", "RIGHT"]

DEFAULT_FINDING_TITLE = "Untitled finding"
MAX_SUGGESTION_LINES = 25
DEFAULT_STORE_PATH = Path("review_findings.json")


def _normalize_title(title: str) -> str:
    cleaned = " ".join((title or "").strip().split())
    return cleaned if cleaned else DEFAULT_FINDING_TITLE


def _clip_suggestion(suggestion: str | None) -> tuple[str | None, bool]:
    if not suggestion:
        return None, False
    if len(suggestion.splitlines()) > MAX_SUGGESTION_LINES:
        return None, True
    return suggestion, False


def _load_findings(store_path: Path) -> list[dict[str, Any]]:
    if not store_path.exists():
        return []
    try:
        return json.loads(store_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save_findings(store_path: Path, findings: list[dict[str, Any]]) -> None:
    store_path.write_text(json.dumps(findings, indent=2), encoding="utf-8")


def _fingerprint(file: str, start_line: int | None, end_line: int | None, title: str, side: str) -> str:
    raw = f"{file}:{start_line}:{end_line}:{side}:{title.lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def add_finding(
    severity: Severity,
    confidence: Confidence,
    category: str,
    file: str,
    title: str,
    description: str,
    start_line: int | None = None,
    end_line: int | None = None,
    suggestion: str | None = None,
    side: DiffSide = "RIGHT",
    store_path: str | Path = DEFAULT_STORE_PATH,
) -> dict[str, Any]:
    """Record a single code review finding with validation and deduplication."""
    if start_line is not None and end_line is None:
        end_line = start_line
    if start_line is None and end_line is not None:
        start_line = end_line

    normalized_title = _normalize_title(title)
    if normalized_title == DEFAULT_FINDING_TITLE:
        return {"success": False, "error": "title must be a non-empty generated headline"}
    if severity not in {"low", "medium", "high", "critical"}:
        return {"success": False, "error": f"Invalid severity: {severity}"}
    if confidence not in {"low", "medium", "high"}:
        return {"success": False, "error": f"Invalid confidence: {confidence}"}
    if side not in {"LEFT", "RIGHT"}:
        return {"success": False, "error": f"Invalid side: {side}"}
    if start_line is not None and end_line is not None and end_line < start_line:
        return {"success": False, "error": "end_line must be >= start_line"}

    clipped_suggestion, suggestion_dropped = _clip_suggestion(suggestion)
    finding_id = _fingerprint(file, start_line, end_line, normalized_title, side)
    path = Path(store_path)
    findings = _load_findings(path)
    for existing in findings:
        if existing.get("id") == finding_id:
            res: dict[str, Any] = {"success": True, "finding_id": finding_id, "duplicate": True}
            if suggestion_dropped:
                res["suggestion_dropped"] = True
            return res

    findings.append({
        "id": finding_id,
        "severity": severity,
        "confidence": confidence,
        "category": category,
        "file": file,
        "start_line": start_line,
        "end_line": end_line,
        "side": side,
        "title": normalized_title,
        "description": description,
        "suggestion": clipped_suggestion,
        "created_at": time.time(),
    })
    _save_findings(path, findings)
    result: dict[str, Any] = {"success": True, "finding_id": finding_id, "duplicate": False}
    if suggestion_dropped:
        result["suggestion_dropped"] = True
        result["warning"] = f"Suggestion exceeded the {MAX_SUGGESTION_LINES}-line cap and was dropped."
    return result
