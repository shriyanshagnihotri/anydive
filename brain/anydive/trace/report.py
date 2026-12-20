"""One-page HTML run report (A-8.5). Signature fixed early for A-10; body lands in a later PR."""

from __future__ import annotations

from pathlib import Path

__all__ = ["export_html"]


def export_html(run: str | Path, home: Path | None = None, *, redact: bool = True) -> str:
    """A self-contained HTML page for ``run``: timeline, commands with per-step model role,
    checks, approvals, model calls and cost. Redacted unless ``redact=False``."""
    raise NotImplementedError("the HTML run report lands with A-8.5")
