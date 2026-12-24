"""Code ke imports se packages nikal kar khud Docker image banata hai (cached).

Koi manual list nahi: har package registry ke weekly downloads se check hota hai,
taake farzi ya naqli (typosquat) package install na ho.
"""

import ast
import asyncio
import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache

BUILD_TIMEOUT = 600
MIN_WEEKLY_DOWNLOADS = 10_000

# sirf woh jahan import name aur package name alag hain
PY_ALIASES = {
    "cv2": "opencv-python-headless", "sklearn": "scikit-learn", "PIL": "pillow",
    "bs4": "beautifulsoup4", "yaml": "pyyaml", "dotenv": "python-dotenv",
    "jwt": "pyjwt", "dateutil": "python-dateutil", "fitz": "pymupdf",
    "docx": "python-docx", "pptx": "python-pptx", "Crypto": "pycryptodome",
    "google.genai": "google-genai", "google.generativeai": "google-generativeai",
    "google.protobuf": "protobuf", "google.auth": "google-auth", "google.oauth2": "google-auth",
    "serial": "pyserial", "attr": "attrs", "OpenSSL": "pyopenssl", "psycopg2": "psycopg2-binary",
    "skimage": "scikit-image", "git": "gitpython", "faiss": "faiss-cpu", "discord": "discord.py",
    "telegram": "python-telegram-bot", "jose": "python-jose", "websocket": "websocket-client",
    "multipart": "python-multipart", "Levenshtein": "levenshtein",
}
LOCAL = {"solution", "test_solution"}
NODE_BUILTINS = set(
    "assert async_hooks buffer child_process cluster console constants crypto dgram dns "
    "domain events fs http http2 https inspector module net os path perf_hooks process "
    "punycode querystring readline repl stream string_decoder timers tls tty url util v8 "
    "vm wasi worker_threads zlib test".split()
)
JS_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\brequire\s*\(\s*|\bimport\s*\(?\s*)['"]([^'"\n]+)['"]"""
)


def python_packages(*sources: str, local: frozenset[str] = frozenset()) -> list[str]:
    modules = set()
    for source in sources:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue  # sandbox khud syntax error batayega
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                if node.module in ("google", "google.cloud"):
                    modules.update(f"{node.module}.{a.name}" for a in node.names)
                else:
                    modules.add(node.module)

    packages = set()
    for module in modules:
        parts = module.split(".")
        top, two = parts[0], ".".join(parts[:2])
        if top in sys.stdlib_module_names or top in LOCAL or top in local:
            continue
        if top == "google":  # "google" namespace hai, package nahi
            if two == "google.cloud" and len(parts) > 2:
                packages.add("google-cloud-" + parts[2].replace("_", "-"))
            elif two in PY_ALIASES:
                packages.add(PY_ALIASES[two])
            continue
        packages.add(PY_ALIASES.get(two) or PY_ALIASES.get(top) or top.replace("_", "-"))
    return sorted(packages)


def node_packages(*sources: str) -> list[str]:
    packages = set()
    for source in sources:
        for spec in JS_IMPORT.findall(source):
            if spec.startswith((".", "/", "node:")):
                continue
            name = "/".join(spec.split("/")[: 2 if spec.startswith("@") else 1])
            if name not in NODE_BUILTINS:
                packages.add(name)
    return sorted(packages)


# ext -> (finder, registry URL, weekly downloads, base image, install command)
ECOSYSTEMS = {
    "py": (
        python_packages,
        "https://pypistats.org/api/packages/{}/recent",
        lambda data: data["data"]["last_week"],
        "python:3.12-slim",
        "RUN pip install --no-cache-dir --only-binary=:all: {}",
    ),
    "js": (
        node_packages,
        "https://api.npmjs.org/downloads/point/last-week/{}",
        lambda data: data["downloads"],
        "node:24-slim",
        # root par install: /workspace se require aur import dono mil jate hain
        "WORKDIR /\nRUN npm install --ignore-scripts --no-audit --no-fund {}",
    ),
}
ECOSYSTEMS["ts"] = ECOSYSTEMS["js"]

SAFE_NAME = re.compile(r"^(@[a-z0-9][\w.-]*/)?[a-zA-Z0-9][\w.-]*$")


@lru_cache(maxsize=1000)  # exceptions cache nahi hoti, to network error dobara try hoga
def _downloads(url: str) -> dict | None:
    request = urllib.request.Request(url, headers={"User-Agent": "CodingAgent/1.0"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None  # package hai hi nahi
            if attempt == 3 or (e.code != 429 and e.code < 500):
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(5 * 2**attempt)  # rate limit (429) par ruk kar dobara


def _run_docker_cli(args: tuple[str, ...], stdin: bytes | None) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["docker", *args],
            input=stdin or b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=BUILD_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return 1, "docker build timed out"
    return proc.returncode, proc.stdout.decode(errors="replace")


async def _docker(*args: str, stdin: bytes | None = None) -> tuple[int, str]:
    # thread mein chalta hai: Windows ke SelectorEventLoop par bhi kaam karta hai
    return await asyncio.to_thread(_run_docker_cli, args, stdin)


def requirement_names(text: str) -> set[str]:
    """requirements.txt se sirf package names (versions, URLs aur pip options ignore)."""
    names = set()
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line or line.startswith("-") or "://" in line or "@" in line:
            continue
        match = re.match(r"[A-Za-z0-9][\w.-]*", line)
        if match:
            names.add(match.group().lower().replace("_", "-"))
    return names


async def ensure_image(
    ext: str, default_image: str, *sources: str, local: frozenset[str] = frozenset(),
    requirements: str = "",
) -> tuple[str, str, bool]:
    """(image, error, fixable). fixable=True: code badalne se masla theek ho sakta hai."""
    if ext not in ECOSYSTEMS:
        return default_image, "", False
    finder, url, weekly, base, install = ECOSYSTEMS[ext]
    packages = finder(*sources, local=local) if local else finder(*sources)
    if ext == "py":  # uvicorn, httpx jaise packages aksar import nahi hote
        packages = sorted({p.lower() for p in packages} | requirement_names(requirements))
    if not packages:
        return default_image, "", False

    tag = f"agent-{ext}:" + hashlib.sha256(" ".join([base, install, *packages]).encode()).hexdigest()[:12]
    if (await _docker("image", "inspect", tag))[0] == 0:
        return tag, "", False  # pehle se bani hui

    rejected = []
    for name in packages:
        if not SAFE_NAME.match(name):
            rejected.append(name)
            continue
        try:
            data = await asyncio.to_thread(_downloads, url.format(urllib.parse.quote(name, safe="@/")))
            if data is None or weekly(data) < MIN_WEEKLY_DOWNLOADS:
                rejected.append(name)
        except Exception as e:
            return default_image, f"Could not check package '{name}': {e}", False
    if rejected:
        return default_image, (
            f"These packages do not exist or are not trusted: {', '.join(rejected)}. "
            "Rewrite using well-known packages or the standard library."
        ), True

    dockerfile = f"FROM {base}\n{install.format(' '.join(packages))}\n"
    print(f"[deps] building {tag}: {packages}")
    code, out = await _docker("build", "-t", tag, "-", stdin=dockerfile.encode())
    if code != 0:
        return default_image, f"Image build failed:\n{out[-1500:]}", False
    return tag, "", False