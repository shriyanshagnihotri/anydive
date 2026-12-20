"""The surfaces' view of A-8's trace store (C-7, ``trace show`` / ``export``, MCP ``get_trace``).

Everything here is a thin layer over :mod:`anydive.trace`; the store, lookup ("last", id
prefixes, paths), summaries and redaction all belong to A-8. The CLI only adds:

* :func:`open_run_sink`, the SQLite sink of one run, so the CLI can tee live output from it
  (``run_task`` would otherwise create the same sink itself);
* :func:`brief`, a compact, model-friendly dict of :class:`anydive.trace.RunSummary` for MCP
  results (A-8 has already redacted typed text in it).
"""

from __future__ import annotations

from typing import Any, Final

from anydive.config import Config
from anydive.trace import RunSummary, SqliteTraceSink

__all__ = ["brief", "open_run_sink"]

_BRIEF: Final = (
    "run_id",
    "target",
    "outcome",
    "started_at",
    "finished_at",
    "duration_ms",
    "instructions",
    "commands",
    "commands_by_type",
    "results_by_status",
    "errors_by_code",
    "approvals_requested",
    "approvals_denied",
    "checks",
    "cost_usd",
    "events",
)


def open_run_sink(cfg: Config, run_id: str) -> SqliteTraceSink:
    """``$ANYDIVE_HOME/runs/<run_id>/trace.db``; the caller closes it (``aclose``).

    Raises ``ValueError`` when ``run_id`` is not usable as a directory name.
    """
    return SqliteTraceSink.for_run(cfg.runs_dir, run_id, record=cfg.record)


def brief(summary: RunSummary) -> dict[str, Any]:
    """The fields of a summary a model needs: outcome, counts, cost, checks, events."""
    data = summary.to_dict()
    return {k: data[k] for k in _BRIEF if k in data}
