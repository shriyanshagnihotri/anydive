"""Policy adapter: ``--policy`` passes through to A-7's loader (C-8).

A-7 owns the policy engine in ``anydive.safety``. This adapter calls
``anydive.safety.load_gate(path, mode=...)`` when it exists and otherwise falls back to the
loop's default gate. Asking for a policy file while the engine is missing is an error, never a
silent allow-all.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import cast

from anydive.interfaces import AllowAllGate, Gate

__all__ = ["PolicyUnavailable", "engine_available", "load_gate"]


class PolicyUnavailable(RuntimeError):
    """A policy file was named but the policy engine (A-7) is not installed."""


def _loader() -> object | None:
    module = importlib.import_module("anydive.safety")
    loader = getattr(module, "load_gate", None)
    return loader if callable(loader) else None


def engine_available() -> bool:
    """True when A-7's ``load_gate`` is importable."""
    return _loader() is not None


def load_gate(path: Path | None, *, interactive: bool) -> Gate:
    """The gate for a run: A-7's engine with ``path`` (or its default policy).

    Raises :class:`PolicyUnavailable` when ``path`` is given and the engine is missing, and
    ``FileNotFoundError`` when ``path`` does not exist.
    """
    if path is not None and not path.is_file():
        raise FileNotFoundError(f"policy file not found: {path}")
    loader = _loader()
    if loader is None:
        if path is not None:
            raise PolicyUnavailable(
                f"cannot apply {path}: the policy engine (A-7, anydive.safety) is not installed "
                "in this build"
            )
        return AllowAllGate()
    mode = "interactive" if interactive else "ci"
    return cast(Gate, loader(path, mode=mode))  # type: ignore[operator]
