"""Standalone Git helper tools for coding agents."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def _run_git(args: list[str], cwd: str | Path = ".", timeout: int = 30) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "success": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except FileNotFoundError:
        return {"success": False, "error": "git CLI is not installed or not in PATH"}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"git command timed out after {timeout}s"}


def git_status(cwd: str | Path = ".") -> dict[str, Any]:
    """Return short git working tree status."""
    return _run_git(["status", "--short", "--branch"], cwd=cwd)


def git_diff(staged: bool = False, path: str | None = None, cwd: str | Path = ".") -> dict[str, Any]:
    """Inspect unstaged or staged git diff."""
    args = ["diff"]
    if staged:
        args.append("--staged")
    if path:
        args.extend(["--", path])
    return _run_git(args, cwd=cwd)


def git_log(limit: int = 10, cwd: str | Path = ".") -> dict[str, Any]:
    """Show recent git commits."""
    n = max(1, min(100, limit))
    return _run_git(["log", f"-n{n}", "--oneline"], cwd=cwd)
