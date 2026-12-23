"""Sandbox mein supported languages. Nayi language = LANGUAGES mein ek entry."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    ext: str
    image: str
    run: str          # container ke andar chalne wali command
    test_hint: str    # test likhne wale LLM ke liye
    timeout: int = 30
    main_pattern: str = ""   # code ke apne main / public class ko test se takrane se rokta hai
    main_replace: str = ""
    validator: str = ""     # set ho to LLM tests ke bajaye ye fixed Python check chalta hai
    test_ext: str = ""      # jab test kisi aur language mein ho (SQL, Assembly)
    memory: str = "512m"

    @property
    def solution_file(self) -> str:
        return f"solution.{self.ext}"

    @property
    def test_file(self) -> str:
        if self.validator:
            return "test_solution.py"
        return f"test_solution.{self.test_ext or self.ext}"

    @property
    def command(self) -> str | None:
        return None if self.test_file.endswith(".py") else self.run

    def prepare(self, code: str) -> str:
        """Sirf sandbox wali copy badalti hai, save hone wala code nahi."""
        if not self.main_pattern:
            return code
        return re.sub(self.main_pattern, self.main_replace, code)


JSON_CHECK = """
import json

def reject(value):
    raise ValueError(f"invalid JSON constant: {value}")

with open("solution.json", encoding="utf-8") as f:
    json.load(f, parse_constant=reject)
"""

CSS_CHECK = r"""
import re

def check_css(css):
    css = re.sub(r'/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', "", css, flags=re.S)
    assert "/*" not in css, "unclosed comment"
    assert '"' not in css and "'" not in css, "unclosed string"
    stack = []
    for ch in css:
        if ch in "{([":
            stack.append(ch)
        elif ch in "})]":
            assert stack and stack.pop() + ch in ("{}", "()", "[]"), f"unexpected {ch}"
    assert not stack, f"unclosed {stack}"
"""

HTML_CHECK = CSS_CHECK + """
from html.parser import HTMLParser

VOID = set("area base br col embed hr img input link meta source track wbr".split())
OPTIONAL = set("html head body p li dt dd tr td th thead tbody tfoot option optgroup colgroup".split())

class Checker(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_data(self, data):
        if self.stack and self.stack[-1] == "style":
            check_css(data)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        assert tag in self.stack, f"line {self.getpos()[0]}: </{tag}> without opening tag"
        while (top := self.stack.pop()) != tag:
            assert top in OPTIONAL, f"line {self.getpos()[0]}: <{top}> not closed"

checker = Checker()
with open("solution.html", encoding="utf-8") as f:
    checker.feed(f.read())
checker.close()
left = [t for t in checker.stack if t not in OPTIONAL]
assert not left, f"unclosed tags: {left}"
"""

CSS_FILE_CHECK = CSS_CHECK + """
with open("solution.css", encoding="utf-8") as f:
    check_css(f.read())
"""


def _checked(ext: str, validator: str) -> Language:
    return Language(ext, "python:3.12-slim", "python test_solution.py", "", validator=validator)


CSPROJ = (
    '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
    "<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>"
    "<StartupObject>TestSolution</StartupObject><UseAppHost>false</UseAppHost>"
    "<NuGetAudit>false</NuGetAudit>"
    "</PropertyGroup></Project>"
)


LANGUAGES: dict[str, Language] = {
    "csharp": Language(
        "cs", "mcr.microsoft.com/dotnet/sdk:10.0",
        "mkdir -p /tmp/p && cp solution.cs test_solution.cs /tmp/p/ && cd /tmp/p && "
        f"echo '{CSPROJ}' > t.csproj && "
        "echo '<configuration><packageSources><clear/></packageSources></configuration>' > nuget.config "
        "&& dotnet run",
        "Define `class TestSolution` with static void Main. Throw an exception on failure. "
        "No top-level statements.",
        timeout=90, memory="1g",
    ),
    "sql": Language(
        "sql", "python:3.12-slim", "python test_solution.py",
        "Write the test in Python. Use sqlite3 in memory, create any tables and sample rows "
        "needed, execute the contents of solution.sql (SQLite dialect) and assert on results.",
        test_ext="py",
    ),
    "swift": Language(
        "swift", "swift:6.1",
        "cp test_solution.swift /tmp/main.swift && "
        "swiftc solution.swift /tmp/main.swift -o /tmp/t && /tmp/t",
        "Write top-level code and use precondition. The code is compiled together with the test.",
        timeout=120, memory="1g", main_pattern=r"@main\b",
    ),
    "kotlin": Language(
        "kt", "agent-kotlin",
        "kotlinc solution.kt test_solution.kt -include-runtime -d /tmp/t.jar && "
        "java -ea -cp /tmp/t.jar Test_solutionKt",
        "Write a top-level fun main() and use check(). No imports for the code under test.",
        timeout=120, memory="1g",
        main_pattern=r"\bfun\s+main\s*\(", main_replace="fun solutionMain(",
    ),
    "scala": Language(
        "scala", "agent-scala",
        "scalac -d /tmp solution.scala test_solution.scala && "
        "java -cp /tmp:$(find /opt/scala -name '*.jar' | tr '\\n' ':') TestSolution",
        "Define `object TestSolution` with def main(args: Array[String]): Unit and use assert.",
        timeout=120, memory="1g",
    ),
    "r": Language(
        "R", "r-base:latest", "Rscript test_solution.R",
        'Use source("solution.R") and stopifnot.',
    ),
    "dart": Language(
        "dart", "dart:stable", "dart --enable-asserts test_solution.dart",
        "Use import 'solution.dart'; and assert inside main.", timeout=60,
    ),
    "matlab": Language(
        "m", "gnuoctave/octave:9.4.0", "octave-cli --quiet test_solution.m",
        'Octave, not MATLAB toolboxes. Start with `1;` then `source("solution.m");` and use assert.',
        timeout=60, main_pattern=r"\A", main_replace="1;\n",
    ),
    "assembly": Language(
        "s", "gcc:14",
        "gcc -c solution.s -o /tmp/s.o && objcopy --redefine-sym main=solution_main /tmp/s.o && "
        "gcc test_solution.c /tmp/s.o -o /tmp/t && /tmp/t",
        "Write the test in C: declare the assembly functions, call them from main, use assert.h. "
        "The code is x86-64 GNU as.",
        test_ext="c", timeout=60,
    ),
    "html": _checked("html", HTML_CHECK),
    "css": _checked("css", CSS_FILE_CHECK),
    "json": _checked("json", JSON_CHECK),
    "python": Language(
        "py", "python:3.12-slim", "python test_solution.py",
        "Import from `solution`. Run asserts at module level. No pytest.",
    ),
    "javascript": Language(
        "js", "node:24-slim", "node test_solution.js",
        "Use require('./solution.js') and node:assert. solution.js must export with module.exports.",
    ),
    "typescript": Language(
        "ts", "node:24-slim", "node test_solution.ts",
        "Import from './solution.ts' and use node:assert. Only erasable type syntax "
        "(no enum or namespace). Use `import type` for types.",
    ),
    "java": Language(
        "java", "eclipse-temurin:21-jdk",
        "javac -d /tmp solution.java test_solution.java && java -ea -cp /tmp TestSolution",
        "Define `class TestSolution` (not public) with a main method. Use assert. "
        "Call the classes in the code directly, without imports.",
        timeout=60,
        main_pattern=r"\bpublic\s+(?=(?:(?:final|abstract)\s+)?(?:class|record|interface|enum)\b)",
    ),
    "c": Language(
        "c", "gcc:14",
        "gcc test_solution.c -o /tmp/t -lm && /tmp/t",
        'Start with `#define main solution_main`, then `#include "solution.c"`, then '
        "`#undef main`, then write int main using assert.h.",
        timeout=60,
    ),
    "cpp": Language(
        "cpp", "gcc:14",
        "g++ -std=c++20 test_solution.cpp -o /tmp/t && /tmp/t",
        'Start with `#define main solution_main`, then `#include "solution.cpp"`, then '
        "`#undef main`, then write int main using <cassert>.",
        timeout=60,
    ),
    "go": Language(
        "go", "golang:1.24",
        "go run solution.go test_solution.go",
        "Use `package main` with func main, and panic on failure. Do not use the testing package.",
        timeout=90,
        main_pattern=r"(?m)^func\s+main\s*\(\s*\)",
        main_replace="func solutionMain()",
    ),
    "rust": Language(
        "rs", "rust:1-slim",
        "rustc test_solution.rs -o /tmp/t && /tmp/t",
        'Start with `include!("solution.rs");`, then fn main using assert! or assert_eq!.',
        timeout=90,
        main_pattern=r"\bfn\s+main\s*\(\s*\)",
        main_replace="fn solution_main()",
    ),
    "php": Language(
        "php", "php:8.3-cli",
        "php -d zend.assertions=1 -d assert.exception=1 test_solution.php",
        "Start with <?php, use require 'solution.php' and assert().",
    ),
    "ruby": Language(
        "rb", "ruby:3.3-slim", "ruby test_solution.rb",
        "Use require_relative 'solution' and raise on failure.",
    ),
    "bash": Language(
        "sh", "bash:5", "bash test_solution.sh",
        "Start with `set -e`, then `source ./solution.sh`, and exit non-zero on failure.",
    ),
}

ALIASES = {
    "py": "python", "python3": "python",
    "c#": "csharp", "kt": "kotlin", "octave": "matlab", "matlab/octave": "matlab",
    "asm": "assembly", "x86 assembly": "assembly", "x86-64 assembly": "assembly",
    "sqlite": "sql",
    "html5": "html", "html/css": "html", "css3": "css",
    "js": "javascript", "node": "javascript", "nodejs": "javascript", "node.js": "javascript",
    "ts": "typescript",
    "c++": "cpp",
    "golang": "go",
    "shell": "bash", "sh": "bash",
}


def get_language(name: str) -> Language | None:
    key = (name or "").strip().lower()
    key = ALIASES.get(key, key)
    if key not in LANGUAGES and key.startswith("python"):
        key = "python"
    return LANGUAGES.get(key)