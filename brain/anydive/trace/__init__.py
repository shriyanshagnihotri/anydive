"""C-7 trace store, reading, redacted export and reports (A-8).

Writing: :class:`SqliteTraceSink` is the default sink of ``run_task`` for real runs
(``$ANYDIVE_HOME/runs/<run_id>/trace.db``); ``trace_path=`` still writes JSON lines.

Reading (A-10's ``trace show`` / ``trace export`` and MCP ``get_trace``): :func:`list_runs`,
:func:`resolve_run`, :func:`load_trace`, :func:`show_run`, :func:`export_jsonl`,
:func:`write_jsonl`, :func:`export_html`. C-11 metrics for the bench: :func:`run_metrics`,
:func:`metrics_for`.
"""

from anydive.trace.api import (
    JSONL_NAME,
    RoleUsage,
    RunInfo,
    RunSummary,
    TraceNotFound,
    default_home,
    export_events,
    export_jsonl,
    list_runs,
    load_trace,
    resolve_run,
    show_run,
    summarize,
    write_jsonl,
)
from anydive.trace.metrics import RunMetrics, metrics_for, run_metrics
from anydive.trace.model import Trace, TraceError, parse_jsonl, trace_from_events
from anydive.trace.redact import fingerprint, redact_event, redact_text
from anydive.trace.report import export_html, render_html
from anydive.trace.sinks import OneApprovalPerCommand
from anydive.trace.store import DB_NAME, SqliteTraceSink, read_events, run_dir

__all__ = [
    "DB_NAME",
    "JSONL_NAME",
    "OneApprovalPerCommand",
    "RoleUsage",
    "RunInfo",
    "RunMetrics",
    "RunSummary",
    "SqliteTraceSink",
    "Trace",
    "TraceError",
    "TraceNotFound",
    "default_home",
    "export_events",
    "export_html",
    "export_jsonl",
    "fingerprint",
    "list_runs",
    "load_trace",
    "metrics_for",
    "parse_jsonl",
    "read_events",
    "redact_event",
    "redact_text",
    "render_html",
    "resolve_run",
    "run_dir",
    "run_metrics",
    "show_run",
    "summarize",
    "trace_from_events",
    "write_jsonl",
]
