"""Standalone test runner tool for production coding agents."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

MAX_OUTPUT_CHARS = 8000


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    return text if len(text) <= limit else text[-limit:]


def run_tests(
    target: str = ".",
    timeout: int = 120,
    cwd: str | Path = ".",
    extra_args: list[str] | None = None,
) -> dict[str, Any]:
    """Run pytest on a target file or directory with timeout."""
    cmd = [sys.executable, "-m", "pytest", target]
    if extra_args:
        cmd.extend(extra_args)

    start = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "success": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": _truncate(proc.stdout),
            "stderr": _truncate(proc.stderr),
            "duration_sec": round(time.time() - start, 3),
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "exit_code": None,
            "error": f"Tests timed out after {timeout}s",
            "duration_sec": round(time.time() - start, 3),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}
