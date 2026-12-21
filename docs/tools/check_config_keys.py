"""Check docs/configuration.md against brain/anydive/config.py (A-11.3).

The configuration page must document exactly the settings the loader reads:

- every environment variable read by ``config.py`` is in the "Environment variables" table, and
  every row of that table is read by ``config.py``;
- every ``section.key`` the loader reads from ``anydive.toml`` is in the config file table, and
  every row of that table is read by the loader;
- every key in the page's TOML example is one the loader reads;
- every row of the "Other environment variables" table, and every ``ANYDIVE_*`` name mentioned
  in README.md, the A-11 docs or examples/, is read somewhere in the code.

The loader is read as source (its AST), not imported, so this runs with the standard library
only. Usage, from anywhere in the repo:

    python3 docs/tools/check_config_keys.py

Exit status 1 on any mismatch.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PY = ROOT / "brain" / "anydive" / "config.py"
CONFIG_MD = ROOT / "docs" / "configuration.md"
CODE_DIRS = ("brain/anydive", "bench/anydive_bench", "executor", "shims/macos/Sources")
#: Shell scripts that read ``ANYDIVE_*`` variables as ``$NAME`` or ``${NAME...}``.
SHELL_SCRIPTS = ("install.sh",)
CODE_SUFFIXES = (".py", ".go", ".swift")
#: Docs owned by A-11 that may name environment variables.
DOC_GLOBS = ("README.md", "docs/*.md", "docs/targets/*.md", "examples/**/*.md", "examples/**/*.sh")

ENV_NAME = re.compile(r"^(?:ANYDIVE_[A-Z0-9_]+|[A-Z][A-Z0-9]*_API_KEY)$")
ENV_IN_TEXT = re.compile(r"\bANYDIVE_[A-Z0-9_]+\b")
TOML_KEY = re.compile(r"^[a-z_]+\.[a-z_]+$")
ROW_FIRST_CELL = re.compile(r"^\|\s*`([^`]+)`\s*\|")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
FENCE = re.compile(r"^\s{0,3}(```|~~~)(\w*)")


@dataclass
class CodeSettings:
    """What the loader reads."""

    env: set[str] = field(default_factory=set)
    keys: set[str] = field(default_factory=set)


def _const_str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _section_of(node: ast.AST) -> str | None:
    """``data.get("section", ...)`` -> ``"section"``."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "data"
        and node.args
    ):
        return _const_str(node.args[0])
    return None


def read_code_settings(source: str) -> CodeSettings:
    """Environment variables and ``section.key`` names that ``config.py`` reads."""
    tree = ast.parse(source)
    found = CodeSettings()
    sections: dict[str, str] = {}  # local variable -> TOML section
    roles: list[str] = []
    for node in ast.walk(tree):
        text = _const_str(node)
        if text is not None and ENV_NAME.match(text):
            found.env.add(text)
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            section = _section_of(node.value)
            if isinstance(target, ast.Name) and section is not None:
                sections[target.id] = section
        if isinstance(node, ast.AnnAssign | ast.Assign):
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            if isinstance(target, ast.Name) and target.id == "ROLES" and node.value is not None:
                roles = [s for s in (_const_str(e) for e in ast.walk(node.value)) if s]
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        # helper(section_var, "key", ...) such as _positive_int(capture_section, "max_fps", 4)
        if len(node.args) >= 2 and isinstance(node.args[0], ast.Name):
            key = _const_str(node.args[1])
            if node.args[0].id in sections and key is not None:
                found.keys.add(f"{sections[node.args[0].id]}.{key}")
        # section_var.get("key") or data.get("section", {}).get("key")
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
            key = _const_str(node.args[0])
            owner = node.func.value
            section = sections.get(owner.id) if isinstance(owner, ast.Name) else _section_of(owner)
            if key is not None and section is not None:
                found.keys.add(f"{section}.{key}")
    found.keys.update(f"models.{role}" for role in roles)
    return found


@dataclass
class DocSettings:
    """What the configuration page documents."""

    env: set[str] = field(default_factory=set)
    other_env: set[str] = field(default_factory=set)
    keys: set[str] = field(default_factory=set)
    example_keys: set[str] = field(default_factory=set)


def _flatten(data: dict[str, object], prefix: str = "") -> Iterator[str]:
    for key, value in data.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            yield from _flatten(value, name)
        else:
            yield name


def read_doc_settings(markdown: str) -> DocSettings:
    """Table rows and TOML example keys from the configuration page."""
    found = DocSettings()
    heading = ""
    fence: str | None = None
    block: list[str] = []
    for line in markdown.splitlines():
        match = FENCE.match(line)
        if match:
            if fence is None:
                fence, block = match.group(2) or "text", []
            else:
                if fence == "toml":
                    found.example_keys.update(_flatten(tomllib.loads("\n".join(block))))
                fence = None
            continue
        if fence is not None:
            block.append(line)
            continue
        head = HEADING.match(line)
        if head:
            heading = head.group(2).lower()
            continue
        row = ROW_FIRST_CELL.match(line)
        if not row:
            continue
        cell = row.group(1)
        if ENV_NAME.match(cell):
            (found.other_env if "other" in heading else found.env).add(cell)
        elif TOML_KEY.match(cell):
            found.keys.add(cell)
    return found


def _code_files() -> Iterable[Path]:
    for top in CODE_DIRS:
        for path in (ROOT / top).rglob("*"):
            if path.suffix in CODE_SUFFIXES and "/proto/" not in path.as_posix():
                yield path


def env_names_in_code() -> set[str]:
    """Every ``ANYDIVE_*`` or ``*_API_KEY`` string literal anywhere in the code."""
    names: set[str] = set()
    literal = re.compile(r"[\"'](ANYDIVE_[A-Z0-9_]+|[A-Z][A-Z0-9]*_API_KEY)[\"']")
    for path in _code_files():
        names.update(literal.findall(path.read_text(encoding="utf-8", errors="replace")))
    shell = re.compile(r"\$\{?(ANYDIVE_[A-Z0-9_]+)")
    for name in SHELL_SCRIPTS:
        script = ROOT / name
        if script.is_file():
            names.update(shell.findall(script.read_text(encoding="utf-8")))
    return names


def env_names_in_docs() -> dict[str, list[str]]:
    """``ANYDIVE_*`` names mentioned in A-11's docs, with where."""
    seen: dict[str, list[str]] = {}
    for pattern in DOC_GLOBS:
        for path in sorted(ROOT.glob(pattern)):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for name in ENV_IN_TEXT.findall(line):
                    seen.setdefault(name, []).append(f"{path.relative_to(ROOT)}:{number}")
    return seen


def compare(code: CodeSettings, docs: DocSettings, in_code: set[str]) -> list[str]:
    """Human-readable problems, empty when the page matches the code."""
    problems: list[str] = []
    for name in sorted(code.env - docs.env):
        problems.append(f"config.py reads {name}, but the Environment variables table lacks it")
    for name in sorted(docs.env - code.env):
        problems.append(f"Environment variables table lists {name}, which config.py does not read")
    for key in sorted(code.keys - docs.keys):
        problems.append(f"config.py reads {key}, but the config file table lacks it")
    for key in sorted(docs.keys - code.keys):
        problems.append(f"config file table lists {key}, which config.py does not read")
    for key in sorted(docs.example_keys - code.keys):
        problems.append(f"the TOML example sets {key}, which config.py does not read")
    for name in sorted(docs.other_env - in_code):
        problems.append(f"Other environment variables lists {name}, which no code reads")
    return problems


def main(argv: list[str]) -> int:
    """Entry point. No arguments."""
    if argv:
        print(__doc__)
        return 2
    code = read_code_settings(CONFIG_PY.read_text(encoding="utf-8"))
    docs = read_doc_settings(CONFIG_MD.read_text(encoding="utf-8"))
    in_code = env_names_in_code()
    problems = compare(code, docs, in_code)
    for name, where in sorted(env_names_in_docs().items()):
        if name not in in_code:
            problems.append(f"{name} is mentioned at {', '.join(where)} but no code reads it")
    for problem in problems:
        print(f"check_config_keys: {problem}")
    print(
        f"check_config_keys: {len(code.env)} variables and {len(code.keys)} keys in config.py, "
        f"{len(problems)} problems"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
