import os
from pathlib import Path

from langchain_core.tools import tool

from FUNCTIONS.code_function.important_tools import (
    fetch_url,
    git_diff,
    git_log,
    git_status,
    list_files,
    read_file,
    search_code,
)
from FUNCTIONS.code_function.important_tools.search import tavily_search

WORKSPACE = Path(os.getenv("AGENT_WORKSPACE", ".")).resolve()


def resolve_path(path: str) -> Path:
    """Relative path ko workspace ke andar resolve karta hai."""
    return (WORKSPACE / path).resolve()


def is_blocked(path: str) -> bool:
    p = resolve_path(path)
    return not p.is_relative_to(WORKSPACE) or p.name.startswith(".env")


DENIED = {"success": False, "error": "Access denied"}


@tool
def tool_read_file(path: str, start_line: int = 1, end_line: int | None = None) -> dict:
    """Read a text file with line numbers."""
    if is_blocked(path):
        return DENIED
    return read_file(path=str(resolve_path(path)), start_line=start_line, end_line=end_line)


@tool
def tool_list_files(directory: str = ".", recursive: bool = False) -> dict:
    """List files in a directory."""
    if is_blocked(directory):
        return DENIED
    return list_files(directory=str(resolve_path(directory)), recursive=recursive)


@tool
def tool_search_code(pattern: str, directory: str = ".") -> dict:
    """Search for a regex pattern across project files."""
    if is_blocked(directory):
        return DENIED
    result = search_code(pattern=pattern, directory=str(resolve_path(directory)))
    if result["success"]:
        result["matches"] = [m for m in result["matches"] if not is_blocked(m["file"])]
    return result


@tool
def tool_git_status() -> dict:
    """Return short git status."""
    return git_status(cwd=WORKSPACE)


@tool
def tool_git_diff(staged: bool = False, path: str | None = None) -> dict:
    """Return git diff."""
    if path and is_blocked(path):
        return DENIED
    return git_diff(staged=staged, path=path, cwd=WORKSPACE)


@tool
def tool_git_log(limit: int = 10) -> dict:
    """Return recent git commits."""
    return git_log(limit=limit, cwd=WORKSPACE)


@tool
def tool_fetch_url(url: str) -> dict:
    """Fetch a webpage or API endpoint via GET."""
    return fetch_url(url=url)


AGENT_TOOLS = [
    tool_read_file,
    tool_list_files,
    tool_search_code,
    tool_git_status,
    tool_git_diff,
    tool_git_log,
    tool_fetch_url,
    tavily_search,
]