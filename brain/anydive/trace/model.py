"""A run's C-7 rows in memory, independent of where they were stored (JSON lines or SQLite).

``Trace`` has the same shape as the bench's ``anydive_bench.trace.Trace`` so the bench can switch
to :mod:`anydive.trace` without touching its metrics.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from anydive.proto import (
    TRACE_EVENT_ROW_TYPES,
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

__all__ = ["Trace", "TraceError", "decode_row", "parse_jsonl", "trace_from_events"]

log = logging.getLogger(__name__)


class TraceError(ValueError):
    """A trace could not be read."""


@dataclass(frozen=True, slots=True)
class Trace:
    """All rows of one run in the order written. ``run`` is the last run row seen (the final
    state); ``events`` keeps the raw stream for export."""

    run: RunRow | None = None
    instructions: tuple[InstructionRow, ...] = ()
    frames: tuple[FrameRow, ...] = ()
    model_calls: tuple[ModelCallRow, ...] = ()
    commands: tuple[CommandRow, ...] = ()
    results: tuple[ResultRow, ...] = ()
    approvals: tuple[ApprovalRow, ...] = ()
    checks: tuple[CheckRow, ...] = ()
    events: tuple[EventRow, ...] = ()
    raw: tuple[TraceEvent, ...] = field(default=(), repr=False)

    @property
    def run_id(self) -> str | None:
        """The run's id, from its run row or else any event."""
        if self.run is not None:
            return self.run.run_id
        return self.raw[0].run_id if self.raw else None


def decode_row(event: TraceEvent) -> Any:
    """The typed C-7 row of ``event``. A row that does not validate (e.g. a value a newer
    loop added to an enum) is kept unvalidated rather than lost."""
    model = TRACE_EVENT_ROW_TYPES[event.kind]
    try:
        return model.model_validate(event.row)
    except ValidationError as exc:
        log.debug("keeping an unvalidated %s row: %s", event.kind, exc)
        return model.model_construct(**event.row)


def trace_from_events(events: Iterable[TraceEvent]) -> Trace:
    """Build a ``Trace`` from events in written order."""
    raw = tuple(events)
    run: RunRow | None = None
    rows: dict[type, list[Any]] = {}
    for event in raw:
        row = decode_row(event)
        if isinstance(row, RunRow):
            run = row
        else:
            rows.setdefault(type(row), []).append(row)

    def get(kind: type) -> tuple[Any, ...]:
        return tuple(rows.get(kind, ()))

    return Trace(
        run=run,
        instructions=get(InstructionRow),
        frames=get(FrameRow),
        model_calls=get(ModelCallRow),
        commands=get(CommandRow),
        results=get(ResultRow),
        approvals=get(ApprovalRow),
        checks=get(CheckRow),
        events=get(EventRow),
        raw=raw,
    )


def parse_jsonl(lines: Iterable[str]) -> list[TraceEvent]:
    """``TraceEvent`` per non-blank JSON line. Raises :class:`TraceError` naming the line."""
    out: list[TraceEvent] = []
    for n, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            out.append(TraceEvent.model_validate(json.loads(line)))
        except (ValueError, TypeError) as exc:
            raise TraceError(f"line {n}: {exc}") from exc
    return out


def read_jsonl(path: Path) -> list[TraceEvent]:
    """Events of a JSON-lines trace file."""
    with path.open(encoding="utf-8") as f:
        return parse_jsonl(f)
