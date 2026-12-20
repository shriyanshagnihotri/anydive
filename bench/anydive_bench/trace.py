"""Read a C-7 trace into plain rows, independent of where it is stored.

W-1 traces are JSON lines of ``TraceEvent`` (the C-6 default ``JsonLinesTraceSink``). When A-8's
SQLite store lands, a second reader fills the same ``Trace``; the metrics never see storage.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from anydive.proto import (
    ApprovalRow,
    CheckRow,
    CommandRow,
    EventRow,
    FrameRow,
    InstructionRow,
    ModelCallRow,
    ResultRow,
    RunRow,
    TraceEvent,
)


class TraceError(ValueError):
    """A trace line could not be read."""


@dataclass(frozen=True, slots=True)
class Trace:
    """All rows of one run, in file order. ``run`` is the last run row seen (the final one)."""

    run: RunRow | None = None
    instructions: tuple[InstructionRow, ...] = ()
    frames: tuple[FrameRow, ...] = ()
    model_calls: tuple[ModelCallRow, ...] = ()
    commands: tuple[CommandRow, ...] = ()
    results: tuple[ResultRow, ...] = ()
    approvals: tuple[ApprovalRow, ...] = ()
    checks: tuple[CheckRow, ...] = ()
    events: tuple[EventRow, ...] = ()


@dataclass(slots=True)
class _Builder:
    run: RunRow | None = None
    rows: dict[type, list[object]] = field(default_factory=dict)

    def add(self, row: object) -> None:
        if isinstance(row, RunRow):
            self.run = row
        else:
            self.rows.setdefault(type(row), []).append(row)

    def get[T](self, kind: type[T]) -> tuple[T, ...]:
        return tuple(r for r in self.rows.get(kind, ()) if isinstance(r, kind))


def parse_events(lines: Iterable[str]) -> Trace:
    """Build a ``Trace`` from JSON lines of ``TraceEvent``. Blank lines are skipped."""
    b = _Builder()
    for n, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            event = TraceEvent.model_validate(json.loads(line))
            b.add(event.decode_row())
        except (ValueError, TypeError) as exc:
            raise TraceError(f"line {n}: {exc}") from exc
    return Trace(
        run=b.run,
        instructions=b.get(InstructionRow),
        frames=b.get(FrameRow),
        model_calls=b.get(ModelCallRow),
        commands=b.get(CommandRow),
        results=b.get(ResultRow),
        approvals=b.get(ApprovalRow),
        checks=b.get(CheckRow),
        events=b.get(EventRow),
    )


def read_trace(path: Path) -> Trace:
    """Read a JSON-lines trace file."""
    with path.open(encoding="utf-8") as f:
        return parse_events(f)
