"""Standalone non-blocking background command execution tool."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

TASK_ROOT = Path(tempfile.gettempdir()) / "standalone-background-tasks"
TASK_PREFIX = "cmd"
TASK_KIND = "sandbox_command"
DEFAULT_TIMEOUT_SECONDS = 3600
MAX_TIMEOUT_SECONDS = 86_400
MAX_ACTIVE_TASKS = 4
_PROCS: dict[str, subprocess.Popen] = {}


def _task_dir(task_id: str) -> Path:
    return TASK_ROOT / task_id


def _load_meta(task_id: str) -> dict[str, Any] | None:
    meta_file = _task_dir(task_id) / "meta.json"
    if not meta_file.exists():
        return None
    try:
        return json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _save_meta(task_id: str, meta: dict[str, Any]) -> None:
    tdir = _task_dir(task_id)
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def _kill_tree(proc: subprocess.Popen) -> None:
    """shell=True hai, is liye shell ke saath us ke child processes bhi band karo."""
    if os.name == "posix":
        os.killpg(proc.pid, signal.SIGKILL)
    else:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    proc.wait(timeout=10)


def _refresh_status(meta: dict[str, Any]) -> dict[str, Any]:
    if meta.get("status") != "running":
        return meta
    proc = _PROCS.get(meta["task_id"])
    started_at = meta.get("started_at", time.time())
    timeout = meta.get("timeout", DEFAULT_TIMEOUT_SECONDS)

    if proc is None:  # agent restart hua: exit code ab pata nahi chal sakta
        meta["status"] = "unknown"
        _save_meta(meta["task_id"], meta)
    elif proc.poll() is not None:  # poll() zombie process ko bhi reap karta hai
        meta["status"] = "completed" if proc.returncode == 0 else "failed"
        meta["exit_code"] = proc.returncode
        meta["finished_at"] = time.time()
        _save_meta(meta["task_id"], meta)
    elif (time.time() - started_at) > timeout:
        task_stop(meta["task_id"])
        meta["status"] = "timed_out"
        meta["finished_at"] = time.time()
        _save_meta(meta["task_id"], meta)
    return meta


def background_execute(command: str, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Start a shell command in the background without blocking."""
    if not command or not command.strip():
        return {"success": False, "error": "command must not be empty"}
    if not isinstance(timeout, int) or not (1 <= timeout <= MAX_TIMEOUT_SECONDS):
        return {"success": False, "error": f"timeout must be between 1 and {MAX_TIMEOUT_SECONDS}s"}

    active = [t for t in task_list() if t.get("status") == "running"]
    if len(active) >= MAX_ACTIVE_TASKS:
        return {"success": False, "error": f"active task limit reached ({MAX_ACTIVE_TASKS})"}

    task_id = f"{TASK_PREFIX}-{uuid.uuid4()}"
    tdir = _task_dir(task_id)
    tdir.mkdir(parents=True, exist_ok=True)
    log_path = tdir / "output.log"

    log_file = open(log_path, "w", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            command, shell=True, stdout=log_file, stderr=subprocess.STDOUT,
            start_new_session=os.name == "posix",
        )
    except Exception as exc:
        log_file.close()
        return {"success": False, "error": str(exc)}
    log_file.close()  # child ke paas apni copy hai
    _PROCS[task_id] = proc

    meta = {
        "task_id": task_id,
        "kind": TASK_KIND,
        "command": command,
        "pid": proc.pid,
        "timeout": timeout,
        "status": "running",
        "started_at": time.time(),
        "log_file": str(log_path),
    }
    _save_meta(task_id, meta)
    return {"success": True, **meta}


def task_status(task_id: str, tail_chars: int = 4000) -> dict[str, Any]:
    """Check the status and latest log output of a background task."""
    meta = _load_meta(task_id)
    if meta is None:
        return {"success": False, "error": f"Task not found: {task_id}"}
    meta = _refresh_status(meta)
    output = ""
    log_path = Path(meta.get("log_file", ""))
    if log_path.exists():
        content = log_path.read_text(encoding="utf-8", errors="replace")
        output = content[-tail_chars:] if len(content) > tail_chars else content
    return {"success": True, "output": output, **meta}


def task_stop(task_id: str) -> dict[str, Any]:
    """Stop a running background task."""
    meta = _load_meta(task_id)
    if meta is None:
        return {"success": False, "error": f"Task not found: {task_id}"}
    proc = _PROCS.get(task_id)
    if proc is not None and proc.poll() is None:
        try:
            _kill_tree(proc)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"success": False, "error": f"Failed to stop process {proc.pid}: {exc}"}
    meta["status"] = "stopped"
    meta["finished_at"] = time.time()
    _save_meta(task_id, meta)
    return {"success": True, **meta}


def task_list() -> list[dict[str, Any]]:
    """List all tracked background tasks."""
    if not TASK_ROOT.exists():
        return []
    tasks: list[dict[str, Any]] = []
    for entry in TASK_ROOT.iterdir():
        if entry.is_dir():
            meta = _load_meta(entry.name)
            if meta is not None:
                tasks.append(_refresh_status(meta))
    return sorted(tasks, key=lambda t: t.get("started_at", 0), reverse=True)