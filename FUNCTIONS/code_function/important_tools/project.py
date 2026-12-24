"""Multi-file project mode ke helpers."""

from pathlib import Path, PurePosixPath

TEST_FILE = "test_project.py"
MAX_FILES = 30
MAX_CHARS = 200_000
READ_EXTS = {".py", ".toml", ".txt", ".yml", ".yaml", ".md"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}


def is_safe_path(path: str) -> bool:
    """Sirf project ke andar ka relative path. Hidden files aur test file block."""
    p = PurePosixPath(path)
    return (
        bool(p.parts)
        and "\\" not in path
        and ":" not in path
        and not p.is_absolute()
        and not any(part.startswith(".") for part in p.parts)
        and path != TEST_FILE
    )


def merge_files(old: dict[str, str], items: list) -> dict[str, str]:
    """LLM ki di hui files purani files par lagata hai (baqi files waisi rehti hain)."""
    files = dict(old)
    for item in items:
        path = item.path.strip().removeprefix("./")
        if not is_safe_path(path):
            print(f"[PROJECT]: unsafe path ignored: {item.path}")
            continue
        files[path] = item.content.rstrip() + "\n"
    if len(files) > MAX_FILES or sum(map(len, files.values())) > MAX_CHARS:
        raise ValueError("Project bohat bara hai (MAX_FILES / MAX_CHARS)")
    return files


def render_files(files: dict[str, str]) -> str:
    return "\n".join(f"### {path}\n```\n{code}```" for path, code in sorted(files.items()))


def local_modules(files: dict[str, str]) -> set[str]:
    """Project ke apne module names, taake inhein pip package na samjha jaye."""
    return {
        PurePosixPath(part).stem
        for path in files
        if path.endswith(".py")
        for part in PurePosixPath(path).parts
    }


def load_directory(root: Path, is_blocked) -> dict[str, str]:
    files: dict[str, str] = {}
    size = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        name = path.name.lower()
        if (
            not path.is_file()
            or path.suffix not in READ_EXTS
            or SKIP_DIRS & set(rel.parts)
            or not is_safe_path(rel.as_posix())
            or "secret" in name
            or "credential" in name
            or is_blocked(str(path))
        ):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        size += len(text)
        if len(files) >= MAX_FILES or size > MAX_CHARS:
            break
        files[rel.as_posix()] = text
    return files