"""Standalone HTTP request and URL fetch tools (Python stdlib only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_TIMEOUT = 15
MAX_BODY_CHARS = 12000


def fetch_url(url: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """Fetch a webpage or API endpoint via GET request."""
    clean_url = (url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        return {"success": False, "error": "URL must start with http:// or https://"}

    req = urllib.request.Request(clean_url, headers={"User-Agent": "CodingAgent/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {
                "success": 200 <= resp.status < 300,
                "status_code": resp.status,
                "url": resp.geturl(),
                "content": raw[:MAX_BODY_CHARS],
                "truncated": len(raw) > MAX_BODY_CHARS,
            }
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return {"success": False, "status_code": exc.code, "error": str(exc.reason), "content": body[:MAX_BODY_CHARS]}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def http_request(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Send an HTTP request (GET/POST/PUT/DELETE/PATCH) with optional JSON body."""
    clean_url = (url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        return {"success": False, "error": "URL must start with http:// or https://"}

    req_headers = {"User-Agent": "CodingAgent/1.0"}
    if headers:
        req_headers.update(headers)

    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(clean_url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {
                "success": 200 <= resp.status < 300,
                "status_code": resp.status,
                "content": raw[:MAX_BODY_CHARS],
                "truncated": len(raw) > MAX_BODY_CHARS,
            }
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return {"success": False, "status_code": exc.code, "error": str(exc.reason), "content": body[:MAX_BODY_CHARS]}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
