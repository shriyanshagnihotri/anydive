"""Python API behind ``anydive trace show`` / ``trace export`` and the MCP ``get_trace`` tool.

A-10 calls these; they never print. ``run`` arguments accept a run id (or a unique prefix of
one), ``"last"``, a run directory, or a ``trace.db`` / ``trace.jsonl`` path. ``home`` defaults
to ``$ANYDIVE_HOME`` (``~/.anydive``). Lookups that find nothing raise :class:`TraceNotFound`.
Everything that leaves the store is redacted unless ``redact=False`` (C-7, A-8.5).
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final, TextIO

from anydive.config import DEFAULT_HOME
from anydive.proto import TraceEvent
from anydive.trace.model import Trace, TraceError, read_jsonl, trace_from_events
from anydive.trace.redact import fingerprint, redact_event, redact_text
from anydive.trace.store import DB_NAME, read_events

__all__ = [
    "JSONL_NAME",
    "RoleUsage",
    "RunInfo",
    "RunSummary",
    "TraceNotFound",
    "default_home",
    "export_events",
    "export_jsonl",
    "list_runs",
    "load_trace",
    "resolve_run",
    "show_run",
    "summarize",
    "write_jsonl",
]

#: File name of a JSON-lines trace inside a run directory.
JSONL_NAME: Final = "trace.jsonl"
_LATEST: Final = frozenset({"last", "latest"})


class TraceNotFound(TraceError, LookupError):
    """No trace matches the given run."""


def default_home() -> Path:
    """``$ANYDIVE_HOME``, else ``~/.anydive`` (C-9)."""
    return Path(os.environ.get("ANYDIVE_HOME") or DEFAULT_HOME).expanduser()


def _trace_file(directory: Path) -> Path | None:
    for name in (DB_NAME, JSONL_NAME):
        if (directory / name).is_file():
            return directory / name
    return None


def _runs_dir(home: Path | None) -> Path:
    return (home or default_home()) / "runs"


def _run_dirs(home: Path | None) -> list[Path]:
    root = _runs_dir(home)
    if not root.is_dir():
        return []
    return [d for d in root.iterdir() if d.is_dir() and _trace_file(d) is not None]


def resolve_run(run: str | Path, home: Path | None = None) -> Path:
    """The trace file (``trace.db`` preferred, else ``trace.jsonl``) of ``run``."""
    path = Path(run).expanduser()
    if isinstance(run, Path) or os.sep in str(run) or path.suffix in {".db", ".jsonl"}:
        if path.is_file():
            return path
        found = _trace_file(path) if path.is_dir() else None
        if found is None:
            raise TraceNotFound(f"no trace at {path}")
        return found
    name = str(run)
    dirs = _run_dirs(home)
    if name in _LATEST:
        if not dirs:
            raise TraceNotFound(f"no runs under {_runs_dir(home)}")
        newest = max(dirs, key=lambda d: (_mtime(d), d.name))
        return _trace_file(newest)  # type: ignore[return-value]
    exact = [d for d in dirs if d.name == name]
    matches = exact or [d for d in dirs if d.name.startswith(name)]
    if len(matches) == 1:
        return _trace_file(matches[0])  # type: ignore[return-value]
    if not matches:
        raise TraceNotFound(f"no run {name!r} under {_runs_dir(home)}")
    raise TraceNotFound(f"run {name!r} is ambiguous: {', '.join(sorted(d.name for d in matches))}")


def _mtime(directory: Path) -> float:
    file = _trace_file(directory)
    return file.stat().st_mtime if file is not None else 0.0


def _events(path: Path) -> list[TraceEvent]:
    try:
        if path.suffix == ".jsonl":
            return read_jsonl(path)
        return list(read_events(path))
    except (OSError, sqlite3.Error) as exc:
        raise TraceError(f"cannot read {path}: {exc}") from exc


def load_trace(run: str | Path, home: Path | None = None) -> Trace:
    """All rows of one run (unredacted; for local use and metrics)."""
    return trace_from_events(_events(resolve_run(run, home)))


# --- list ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunInfo:
    """One line of ``trace list``."""

    run_id: str
    path: str
    started_at: str | None = None
    finished_at: str | None = None
    target: str | None = None
    outcome: str | None = None


def _run_row(path: Path) -> dict[str, Any]:
    if path.suffix == ".jsonl":
        rows = [e.row for e in _events(path) if e.kind == "run"]
        return rows[-1] if rows else {}
    uri = f"file:{path.resolve()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            hit = conn.execute('SELECT row_json FROM "runs" ORDER BY seq LIMIT 1').fetchone()
    except sqlite3.Error:
        return {}
    return json.loads(hit[0]) if hit else {}


def list_runs(home: Path | None = None, *, limit: int | None = 20) -> list[RunInfo]:
    """Runs under ``home``, newest first."""
    dirs = sorted(_run_dirs(home), key=lambda d: (_mtime(d), d.name), reverse=True)
    out: list[RunInfo] = []
    for d in dirs[:limit] if limit is not None else dirs:
        file = _trace_file(d)
        assert file is not None
        try:
            row = _run_row(file)
        except TraceError:
            row = {}
        out.append(
            RunInfo(
                run_id=str(row.get("run_id") or d.name),
                path=str(file),
                started_at=row.get("started_at"),
                finished_at=row.get("finished_at"),
                target=row.get("target"),
                outcome=row.get("outcome"),
            )
        )
    return out


# --- show ---------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RoleUsage:
    """Model calls of one role (planner, easy, judge, repair, actor, ...)."""

    calls: int = 0
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


@dataclass(frozen=True, slots=True)
class RunSummary:
    """What ``trace show`` prints. :meth:`to_dict` is JSON-ready, :meth:`to_text` is for a
    terminal. Typed text never appears; instructions are redacted unless asked otherwise."""

    run_id: str | None
    path: str
    target: str | None = None
    outcome: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    version: str | None = None
    duration_ms: float | None = None
    instructions: tuple[dict[str, Any], ...] = ()
    commands: int = 0
    commands_by_type: dict[str, int] = field(default_factory=dict)
    results_by_status: dict[str, int] = field(default_factory=dict)
    errors_by_code: dict[str, int] = field(default_factory=dict)
    approvals_requested: int = 0
    approvals_denied: int = 0
    checks: tuple[dict[str, Any], ...] = ()
    roles: dict[str, RoleUsage] = field(default_factory=dict)
    cost_usd: float = 0.0
    frames: int = 0
    frames_stored: int = 0
    events: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Plain JSON-ready dict."""
        return asdict(self)

    def to_text(self) -> str:
        """A short human-readable report."""
        lines = [
            f"run      {self.run_id}  ({self.path})",
            f"outcome  {self.outcome}  target {self.target}  version {self.version}",
            f"started  {self.started_at}  finished {self.finished_at}",
        ]
        if self.duration_ms is not None:
            lines.append(f"duration {self.duration_ms / 1000:.1f} s")
        for ins in self.instructions:
            lines.append(f"instr r{ins['revision']} ({ins['source']}): {ins['text']}")
        by_type = ", ".join(f"{k} {v}" for k, v in sorted(self.commands_by_type.items()))
        lines.append(f"commands {self.commands}" + (f" ({by_type})" if by_type else ""))
        if self.results_by_status:
            st = ", ".join(f"{k} {v}" for k, v in sorted(self.results_by_status.items()))
            lines.append(f"results  {st}")
        if self.errors_by_code:
            er = ", ".join(f"{k} {v}" for k, v in sorted(self.errors_by_code.items()))
            lines.append(f"errors   {er}")
        lines.append(
            f"approvals requested {self.approvals_requested}, denied {self.approvals_denied}"
        )
        for c in self.checks:
            lines.append(f"check    {c['verdict']:<7} {c['kind']}  {c.get('evidence_ref') or ''}")
        for role, u in sorted(self.roles.items()):
            lines.append(
                f"model    {role:<8} calls {u.calls}  in {u.tokens_in} (cached {u.tokens_cached})"
                f"  out {u.tokens_out}  {u.cost_usd:.4f} USD"
            )
        lines.append(f"cost     {self.cost_usd:.4f} USD")
        lines.append(f"frames   {self.frames} seen, {self.frames_stored} stored")
        for e in self.events:
            lines.append(f"event    {e['kind']} at {e['at_ms']:.0f} ms: {e['detail']}")
        return "\n".join(lines)


def _brain_end_us(trace: Trace) -> int | None:
    times: list[int] = []
    times += [i.at_us for i in trace.instructions]
    times += [t for c in trace.model_calls for t in (c.started_us, c.finished_us) if t is not None]
    times += [t for c in trace.commands for t in (c.announced_us, c.ready_us) if t is not None]
    times += [t for c in trace.checks for t in (c.started_us, c.finished_us) if t is not None]
    times += [a.decided_us or a.requested_us for a in trace.approvals]
    times += [e.at_us for e in trace.events]
    return max(times) if times else None


def summarize(trace: Trace, path: str = "", *, redact: bool = True) -> RunSummary:
    """The :class:`RunSummary` of a loaded trace."""
    clean = redact_text if redact else (lambda s: s)
    roles: dict[str, RoleUsage] = {}
    for c in trace.model_calls:
        u = roles.get(str(c.role), RoleUsage())
        roles[str(c.role)] = RoleUsage(
            calls=u.calls + 1,
            tokens_in=u.tokens_in + (c.input_tokens or 0),
            tokens_cached=u.tokens_cached + (c.cached_tokens or 0),
            tokens_out=u.tokens_out + (c.output_tokens or 0),
            cost_usd=round(u.cost_usd + (c.cost_usd or 0.0), 6),
        )
    run = trace.run
    end = _brain_end_us(trace)
    return RunSummary(
        run_id=trace.run_id,
        path=path,
        target=run.target if run else None,
        outcome=str(run.outcome) if run else None,
        started_at=run.started_at if run else None,
        finished_at=run.finished_at if run else None,
        version=run.version if run else None,
        duration_ms=end / 1000 if end is not None else None,
        instructions=tuple(
            {
                "revision": i.revision,
                "source": str(i.source),
                "text": fingerprint(i.text) if redact else i.text,
            }
            for i in trace.instructions
        ),
        commands=len(trace.commands),
        commands_by_type=dict(Counter(str(c.type) for c in trace.commands)),
        results_by_status=dict(Counter(str(r.status) for r in trace.results)),
        errors_by_code=dict(
            Counter(str(r.error_code) for r in trace.results if r.error_code is not None)
        ),
        approvals_requested=len(trace.approvals),
        approvals_denied=sum(1 for a in trace.approvals if str(a.decision) == "deny"),
        checks=tuple(
            {
                "check_id": c.check_id,
                "kind": c.kind,
                "verdict": str(c.verdict),
                "evidence_ref": clean(c.evidence_ref) if c.evidence_ref else None,
            }
            for c in trace.checks
        ),
        roles=roles,
        cost_usd=round(sum(u.cost_usd for u in roles.values()), 6),
        frames=len(trace.frames),
        frames_stored=sum(1 for f in trace.frames if f.stored_path),
        events=tuple(
            {"kind": str(e.kind), "at_ms": e.at_us / 1000, "detail": clean(e.detail_json)}
            for e in trace.events
        ),
    )


def show_run(run: str | Path, home: Path | None = None, *, redact: bool = True) -> RunSummary:
    """``anydive trace show <run>``."""
    path = resolve_run(run, home)
    return summarize(trace_from_events(_events(path)), str(path), redact=redact)


# --- export -------------------------------------------------------------------------------------


def export_events(
    run: str | Path, home: Path | None = None, *, redact: bool = True
) -> Iterator[TraceEvent]:
    """Every event of ``run`` in written order, redacted unless ``redact=False``."""
    for event in _events(resolve_run(run, home)):
        yield redact_event(event) if redact else event


def export_jsonl(
    run: str | Path, home: Path | None = None, *, redact: bool = True
) -> Iterator[str]:
    """``trace export`` / MCP ``get_trace``: one C-7 ``TraceEvent`` JSON per item, no newline."""
    for event in export_events(run, home, redact=redact):
        yield event.to_json()


def write_jsonl(
    run: str | Path, out: TextIO | Path, home: Path | None = None, *, redact: bool = True
) -> int:
    """Write the export to a file or stream; returns the number of lines."""
    if isinstance(out, Path):
        with out.open("w", encoding="utf-8") as f:
            return write_jsonl(run, f, home, redact=redact)
    n = 0
    for line in export_jsonl(run, home, redact=redact):
        out.write(line + "\n")
        n += 1
    return n
