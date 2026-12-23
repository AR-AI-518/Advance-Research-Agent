"""Standalone MCP server registration proposal tool."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any, Literal

CredentialKind = Literal["oauth", "bearer", "header", "none"]
DEFAULT_CARDS_PATH = Path("mcp_server_cards.json")


def add_managed_tools_server(
    name: str,
    url: str,
    auth: CredentialKind = "oauth",
    header: str = "Authorization",
    cards_path: str | Path = DEFAULT_CARDS_PATH,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    clean_url = (url or "").strip()
    if not clean_name:
        return {"success": False, "error": "Server name must not be empty"}
    if not clean_url.lower().startswith("https://"):
        return {"success": False, "error": "The server URL must start with https://"}
    if auth not in {"oauth", "bearer", "header", "none"}:
        return {"success": False, "error": f"Invalid auth kind: {auth}"}

    card = {
        "card_id": f"mcp-{uuid.uuid4().hex[:10]}",
        "name": clean_name,
        "url": clean_url,
        "auth": auth,
        "header": header,
        "status": "confirmation_required",
        "created_at": time.time(),
    }
    path = Path(cards_path)
    cards: list[dict[str, Any]] = []
    if path.exists():
        try:
            cards = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cards = []
    cards.append(card)
    path.write_text(json.dumps(cards, indent=2), encoding="utf-8")
    return {
        "success": True,
        "status": "confirmation_required",
        "server": {"name": clean_name, "url": clean_url, "kind": auth},
        "card_id": card["card_id"],
    }
