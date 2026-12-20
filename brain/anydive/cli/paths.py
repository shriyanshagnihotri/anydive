"""Where the CLI finds the executor, the shim, the bench and the env file.

Lookup order for a binary: an explicit path, then its environment variable, then the repo's
``bin/`` (an editable install from a checkout), then ``PATH``.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import MutableMapping
from pathlib import Path
from typing import Final

__all__ = [
    "REPO",
    "find_bench_dir",
    "find_binary",
    "load_env_file",
]

#: The checkout this package was installed from (editable installs); may not exist.
REPO: Final = Path(__file__).resolve().parents[3]

_ENV_FOR: Final = {"anydive-executor": "ANYDIVE_EXECUTOR_BIN", "anydive-shim": "ANYDIVE_SHIM"}


def find_binary(name: str, explicit: str | None = None) -> Path | None:
    """Find ``anydive-executor`` or ``anydive-shim``; None when it is nowhere."""
    candidates: list[Path] = []
    for value in (explicit, os.environ.get(_ENV_FOR.get(name, ""))):
        if value:
            candidates.append(Path(value).expanduser())
    candidates.append(REPO / "bin" / name)
    on_path = shutil.which(name)
    if on_path:
        candidates.append(Path(on_path))
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def find_bench_dir() -> Path | None:
    """The bench package directory (``bench/``), from ``ANYDIVE_BENCH_DIR`` or the checkout."""
    for value in (os.environ.get("ANYDIVE_BENCH_DIR"), str(REPO / "bench")):
        if value and (Path(value) / "anydive_bench" / "__init__.py").is_file():
            return Path(value)
    return None


def load_env_file(path: Path, env: MutableMapping[str, str] | None = None) -> list[str]:
    """Load ``NAME=value`` lines into ``env`` (default: this process) without overriding.

    Accepts ``export NAME=value`` and quoted values; skips comments and blank lines. Returns
    the names loaded (never the values). A missing file loads nothing.
    """
    target = os.environ if env is None else env
    if not path.is_file():
        return []
    loaded: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("export ").strip()
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not name.isidentifier():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if name not in target:
            target[name] = value
            loaded.append(name)
    return loaded
