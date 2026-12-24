"""Production-oriented asynchronous code sandbox for coding agents.

Supports:
- AST syntax validation (non-blocking via asyncio.to_thread).
- Isolated Docker execution (non-root user, no network, read-only root, resource limits).
- Container kill on timeout / cancellation (no zombie containers).
- Subprocess fallback without shell=True, with sanitized env, timeout, and
  process-group termination on timeout or cancellation.
- Multi-file Python bundle execution with path-traversal protection.
"""

from __future__ import annotations

import ast
import asyncio
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

SandboxBackend = Literal["auto", "docker", "subprocess"]

DEFAULT_TIMEOUT_SEC = 50
MAX_TIMEOUT_SEC = 300
MAX_OUTPUT_CHARS = 9000
DEFAULT_DOCKER_IMAGE = "python:3.12-slim"

# docker khud fail ho (daemon band, image nahi mili, command nahi mila) to yeh exit codes aate hain
DOCKER_INFRA_EXIT_CODES = (125, 126, 127)

_SAFE_ENV_KEYS = ("PATH", "PYTHONIOENCODING", "LANG", "LC_ALL", "TZ")


@dataclass(frozen=True)
class SandboxPolicy:
    backend: SandboxBackend = "auto"
    docker_image: str = DEFAULT_DOCKER_IMAGE
    memory_limit: str = "512m"
    cpus: str = "1.0"
    pids_limit: int = 128
    network_disabled: bool = True
    read_only_root: bool = True
    user: str = "65534:65534"  # container ke andar root nahi, "nobody" user
    timeout_sec: int = DEFAULT_TIMEOUT_SEC
    max_output_chars: int = MAX_OUTPUT_CHARS
    command: str | None = None  # None = python entry_file


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def _build_sanitized_env() -> dict[str, str]:
    env: dict[str, str] = {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    for key in _SAFE_ENV_KEYS:
        val = os.environ.get(key)
        if val:
            env[key] = val
    return env


def _parse_ast_sync(code: str, filename: str) -> dict[str, Any]:
    try:
        tree = ast.parse(code, filename=filename)
        compile(tree, filename=filename, mode="exec")
        return {"valid": True, "filename": filename, "error": None}
    except SyntaxError as exc:
        return {
            "valid": False,
            "filename": filename,
            "error": exc.msg,
            "line": exc.lineno,
            "offset": exc.offset,
            "text": exc.text,
        }


async def check_python_syntax(code: str, filename: str = "snippet.py") -> dict[str, Any]:
    """Validate Python syntax & compile-ability without blocking the event loop."""
    if not isinstance(code, str) or not code.strip():
        return {"valid": False, "filename": filename, "error": "code must not be empty"}
    return await asyncio.to_thread(_parse_ast_sync, code, filename)


def _kill_process(proc: subprocess.Popen, use_process_group: bool) -> None:
    try:
        if os.name == "posix" and use_process_group:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.kill()
    except (ProcessLookupError, OSError):
        pass


async def _run_cmd_async(
    argv: list[str],
    *,
    cwd: Path,
    timeout_sec: int,
    max_output_chars: int,
    env: dict[str, str] | None = None,
    use_process_group: bool = False,
) -> dict[str, Any]:
    # Popen + thread: Windows ke SelectorEventLoop par asyncio subprocess nahi chalta
    start = time.monotonic()
    proc = subprocess.Popen(
        argv,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=os.name == "posix" and use_process_group,
    )
    try:
        stdout_b, stderr_b = await asyncio.to_thread(proc.communicate, timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        _kill_process(proc, use_process_group)
        try:
            await asyncio.to_thread(proc.communicate, timeout=5)
        except Exception:
            pass
        return {
            "success": False,
            "exit_code": None,
            "error": f"Execution timed out after {timeout_sec}s",
            "stdout": "",
            "stderr": "",
            "duration_sec": round(time.monotonic() - start, 3),
        }
    except asyncio.CancelledError:
        _kill_process(proc, use_process_group)
        raise

    return {
        "success": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": _truncate(stdout_b.decode("utf-8", errors="replace"), max_output_chars),
        "stderr": _truncate(stderr_b.decode("utf-8", errors="replace"), max_output_chars),
        "duration_sec": round(time.monotonic() - start, 3),
    }


# ----------------------------------------------------------------------
# Docker
# ----------------------------------------------------------------------
def _docker_available() -> bool:
    return shutil.which("docker") is not None


async def _kill_container(name: str) -> None:
    """Timeout/cancel par container ko asal mein band karta hai."""
    try:
        await asyncio.to_thread(
            subprocess.run,
            ["docker", "rm", "-f", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except Exception:
        pass


def _open_permissions(root: Path) -> None:
    """tempfile ka folder 0700 hota hai; container ka 'nobody' user use parh nahi sakta.
    Is liye parhne ki ijazat dete hain (writing mount read-only hone ki wajah se wese bhi band hai)."""
    try:
        root.chmod(0o755)
        for p in root.rglob("*"):
            p.chmod(0o755 if p.is_dir() else 0o644)
    except OSError:
        pass


def _build_docker_argv(
    workspace: Path,
    entry_file: str,
    policy: SandboxPolicy,
    container_name: str,
) -> list[str]:
    argv = [
        "docker",
        "run",
        "--rm",
        "--init",
        "--name",
        container_name,
        "--user",
        policy.user,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        policy.memory_limit,
        "--cpus",
        policy.cpus,
        "--pids-limit",
        str(policy.pids_limit),
        "-v",
        f"{workspace}:/workspace:ro",
        "-w",
        "/workspace",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTHONIOENCODING=utf-8",
    ]
    if policy.network_disabled:
        argv.extend(["--network", "none"])
    if policy.read_only_root:
        # compiled languages ko /tmp mein binary chalani aur cache likhni hoti hai
        tmpfs = "/tmp:rw,exec,nosuid,size=256m" if policy.command else "/tmp:rw,noexec,nosuid,size=64m"
        argv.extend(["--read-only", "--tmpfs", tmpfs])
    if policy.command:
        argv.extend(["-e", "HOME=/tmp", "-e", "GOCACHE=/tmp/gocache"])
        # "|| exit 1": code ki failure (126/127) docker ki ghalti na samjhi jaye
        argv.extend([policy.docker_image, "sh", "-c", f"{policy.command} || exit 1"])
    else:
        argv.extend([policy.docker_image, "python", entry_file])
    return argv


PULL_TIMEOUT_SEC = 600


async def _prepare_docker(image: str, cwd: Path) -> str:
    """Daemon check aur image pull run ke timeout se BAHAR. Error string ya "" deta hai."""
    async def docker(*args: str, timeout: int) -> dict[str, Any]:
        return await _run_cmd_async(
            ["docker", *args], cwd=cwd, timeout_sec=timeout, max_output_chars=1500
        )

    res = await docker("version", "--format", "{{.Server.Version}}", timeout=30)
    if not res["success"]:
        return f"Docker daemon is not running: {res.get('stderr') or res.get('error')}"
    if (await docker("image", "inspect", "--format", "{{.Id}}", image, timeout=30))["success"]:
        return ""
    res = await docker("pull", image, timeout=PULL_TIMEOUT_SEC)
    if not res["success"]:
        return f"Could not pull image '{image}': {res.get('stderr') or res.get('error')}"
    return ""


async def _run_docker(workspace: Path, entry_file: str, policy: SandboxPolicy) -> dict[str, Any]:
    _open_permissions(workspace)
    error = await _prepare_docker(policy.docker_image, workspace)
    if error:
        return {"success": False, "backend": "docker", "sandbox_error": True, "error": error}
    name = f"sbx-{uuid.uuid4().hex[:12]}"
    argv = _build_docker_argv(workspace, entry_file, policy, name)
    try:
        result = await _run_cmd_async(
            argv,
            cwd=workspace,
            timeout_sec=policy.timeout_sec,
            max_output_chars=policy.max_output_chars,
            use_process_group=False,
        )
    except asyncio.CancelledError:
        await _kill_container(name)
        raise

    if result.get("exit_code") is None:  # timeout hua: container abhi bhi chal raha ho sakta hai
        await _kill_container(name)

    result["backend"] = "docker"
    if result.get("exit_code") == 137:
        result["error"] = f"Process killed (exit 137), shayad memory limit {policy.memory_limit}"
    # docker khud fail hua (code ka masla nahi): caller ko batao taake LLM se code na badalwaye
    result["sandbox_error"] = result.get("exit_code") in DOCKER_INFRA_EXIT_CODES
    return result


# ----------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------
async def run_in_sandbox_async(
    code: str,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    filename: str = "main.py",
    backend: SandboxBackend = "auto",
    docker_image: str = DEFAULT_DOCKER_IMAGE,
    memory_limit: str = "512m",
    cpus: str = "1.0",
    network_disabled: bool = True,
) -> dict[str, Any]:
    """Run a single Python script asynchronously in an isolated sandbox."""
    if not isinstance(code, str) or not code.strip():
        return {"success": False, "error": "code must not be empty"}
    if not isinstance(timeout, int) or not (1 <= timeout <= MAX_TIMEOUT_SEC):
        return {"success": False, "error": f"timeout must be between 1 and {MAX_TIMEOUT_SEC}s"}

    safe_name = Path(filename).name or "main.py"
    if not safe_name.endswith(".py"):
        safe_name = f"{safe_name}.py"

    syntax = await check_python_syntax(code, filename=safe_name)
    if not syntax["valid"]:
        return {"success": False, "stage": "syntax_check", **syntax}

    policy = SandboxPolicy(
        backend=backend,
        docker_image=docker_image,
        memory_limit=memory_limit,
        cpus=cpus,
        network_disabled=network_disabled,
        timeout_sec=timeout,
    )

    use_docker = (policy.backend == "docker") or (
        policy.backend == "auto" and _docker_available()
    )
    if policy.backend == "docker" and not _docker_available():
        return {
            "success": False,
            "backend": "docker",
            "sandbox_error": True,
            "error": "docker CLI not found in PATH",
        }

    with tempfile.TemporaryDirectory(prefix="async-sandbox-") as tmp_dir:
        workspace = Path(tmp_dir)
        script_path = workspace / safe_name
        script_path.write_text(code, encoding="utf-8", newline="\n")

        if use_docker:
            return await _run_docker(workspace, safe_name, policy)

        argv = [sys.executable, "-I", str(script_path)]
        result = await _run_cmd_async(
            argv,
            cwd=workspace,
            timeout_sec=policy.timeout_sec,
            max_output_chars=policy.max_output_chars,
            env=_build_sanitized_env(),
            use_process_group=True,
        )
        result["backend"] = "subprocess"
        result["warning"] = "Running without container isolation; use backend='docker' for untrusted code."
        return result


async def run_files_in_sandbox_async(
    files: dict[str, str],
    entrypoint: str = "main.py",
    timeout: int = DEFAULT_TIMEOUT_SEC,
    backend: SandboxBackend = "auto",
    docker_image: str = DEFAULT_DOCKER_IMAGE,
    command: str | None = None,
    memory_limit: str = "512m",
) -> dict[str, Any]:
    """Run a multi-file code bundle asynchronously inside an isolated temp dir."""
    if not files:
        return {"success": False, "error": "files must not be empty"}
    if not isinstance(timeout, int) or not (1 <= timeout <= MAX_TIMEOUT_SEC):
        return {"success": False, "error": f"timeout must be between 1 and {MAX_TIMEOUT_SEC}s"}

    policy = SandboxPolicy(
        backend=backend, docker_image=docker_image, timeout_sec=timeout, command=command,
        memory_limit=memory_limit,
    )
    use_docker = (policy.backend == "docker") or (
        policy.backend == "auto" and _docker_available()
    )
    if policy.backend == "docker" and not _docker_available():
        return {
            "success": False,
            "backend": "docker",
            "sandbox_error": True,
            "error": "docker CLI not found in PATH",
        }
    if command and not use_docker:
        return {"success": False, "sandbox_error": True, "error": "Custom commands need Docker"}

    with tempfile.TemporaryDirectory(prefix="async-sandbox-bundle-") as tmp_dir:
        root = Path(tmp_dir).resolve()
        for rel_path, content in files.items():
            target = (root / rel_path).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                return {"success": False, "error": f"Path traversal blocked: {rel_path}"}
            target.parent.mkdir(parents=True, exist_ok=True)
            # Windows par bhi LF: CRLF se Linux container mein bash script toot-ti hai
            target.write_text(content, encoding="utf-8", newline="\n")
            if target.suffix == ".py" and content.strip():  # khali __init__.py theek hai
                syn = await check_python_syntax(content, filename=rel_path)
                if not syn["valid"]:
                    return {"success": False, "stage": "syntax_check", **syn}

        entry = (root / entrypoint).resolve()
        try:
            entry.relative_to(root)
        except ValueError:
            return {"success": False, "error": f"Invalid entrypoint: {entrypoint}"}
        if not entry.exists():
            return {"success": False, "error": f"Entrypoint not found: {entrypoint}"}

        if use_docker:
            return await _run_docker(root, entrypoint, policy)

        env = _build_sanitized_env()
        env["PYTHONPATH"] = str(root)
        result = await _run_cmd_async(
            # "-I" nahi, "-s": isolated mode mein "from solution import ..." fail hota hai
            [sys.executable, "-s", str(entry)],
            cwd=root,
            timeout_sec=policy.timeout_sec,
            max_output_chars=policy.max_output_chars,
            env=env,
            use_process_group=True,
        )
        result["backend"] = "subprocess"
        result["warning"] = "Running without container isolation; use backend='docker' for untrusted code."
        return result


def run_in_sandbox(
    code: str,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    filename: str = "main.py",
    backend: SandboxBackend = "auto",
) -> dict[str, Any]:
    """Synchronous convenience wrapper around `run_in_sandbox_async`."""
    return asyncio.run(
        run_in_sandbox_async(code=code, timeout=timeout, filename=filename, backend=backend)
    )