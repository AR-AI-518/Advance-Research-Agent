"""Standalone automation management tools (CRUD + trigger)."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_STORE_PATH = Path("automations.json")


def _load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(path: Path, records: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def list_automations(store_path: str | Path = DEFAULT_STORE_PATH) -> dict[str, Any]:
    return {"ok": True, "automations": _load(Path(store_path))}


def create_automation(
    prompt: str,
    triggers: list[dict[str, Any]],
    name: str | None = None,
    model_id: str | None = None,
    effort: str | None = None,
    enabled: bool = True,
    store_path: str | Path = DEFAULT_STORE_PATH,
) -> dict[str, Any]:
    if not prompt or not prompt.strip():
        return {"ok": False, "error": "prompt must not be empty"}
    record = {
        "id": f"auto-{uuid.uuid4().hex[:10]}",
        "name": name or prompt[:40],
        "prompt": prompt,
        "triggers": triggers,
        "model_id": model_id,
        "effort": effort,
        "enabled": enabled,
        "run_count": 0,
        "last_triggered_at": None,
        "created_at": time.time(),
    }
    path = Path(store_path)
    records = _load(path)
    records.append(record)
    _save(path, records)
    return {"ok": True, "automation": record}


def update_automation(
    automation_id: str,
    prompt: str | None = None,
    triggers: list[dict[str, Any]] | None = None,
    name: str | None = None,
    model_id: str | None = None,
    effort: str | None = None,
    enabled: bool | None = None,
    store_path: str | Path = DEFAULT_STORE_PATH,
) -> dict[str, Any]:
    path = Path(store_path)
    records = _load(path)
    for rec in records:
        if rec.get("id") == automation_id:
            if prompt is not None:
                rec["prompt"] = prompt
            if triggers is not None:
                rec["triggers"] = triggers
            if name is not None:
                rec["name"] = name
            if model_id is not None:
                rec["model_id"] = model_id
            if effort is not None:
                rec["effort"] = effort
            if enabled is not None:
                rec["enabled"] = enabled
            rec["updated_at"] = time.time()
            _save(path, records)
            return {"ok": True, "automation": rec}
    return {"ok": False, "error": f"Automation not found: {automation_id}"}


def trigger_automation(automation_id: str, store_path: str | Path = DEFAULT_STORE_PATH) -> dict[str, Any]:
    path = Path(store_path)
    records = _load(path)
    for rec in records:
        if rec.get("id") == automation_id:
            rec["run_count"] = rec.get("run_count", 0) + 1
            rec["last_triggered_at"] = time.time()
            _save(path, records)
            return {"ok": True, "triggered": True, "automation_id": automation_id}
    return {"ok": False, "error": f"Automation not found: {automation_id}"}


def delete_automation(automation_id: str, store_path: str | Path = DEFAULT_STORE_PATH) -> dict[str, Any]:
    path = Path(store_path)
    records = _load(path)
    filtered = [r for r in records if r.get("id") != automation_id]
    if len(filtered) == len(records):
        return {"ok": False, "error": f"Automation not found: {automation_id}"}
    _save(path, filtered)
    return {"ok": True, "deleted": True}
