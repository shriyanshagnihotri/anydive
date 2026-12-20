"""The agent driver seam (ADR-0008): how the runner asks something to perform one task run."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from anydive.interfaces import JsonLinesTraceSink
from anydive.proto import TraceEvent

from anydive_bench.tasks import Task


@dataclass(frozen=True, slots=True)
class RunRequest:
    """One run of one task with one model. ``task`` has its placeholders expanded."""

    task: Task
    model: str
    run_id: str
    repeat: int
    trace_path: Path
    workdir: Path
    base_url: str
    executor_url: str | None = None
    seed: int = 0
    placeholders: Mapping[str, str] = field(default_factory=dict)
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RunOutput:
    """How a run ended. ``outcome`` is a C-7 run outcome (success, failure, impossible, aborted,
    error) as the agent reports it; the bench judges success from the assertions, not from this."""

    outcome: str
    error: str | None = None
    detail: str = ""


class AgentDriver(Protocol):
    """Runs one task. Must write a C-7 JSON-lines trace to ``request.trace_path``."""

    name: str

    async def run(self, request: RunRequest) -> RunOutput:
        """Perform the run; may be cancelled at the task's time limit."""
        ...


class TraceWriter:
    """Writes C-7 rows for a run through the default ``JsonLinesTraceSink``, with a brain clock."""

    def __init__(self, path: Path, run_id: str) -> None:
        self.run_id = run_id
        self._sink = JsonLinesTraceSink(path)
        self._t0 = time.monotonic()

    def now_us(self) -> int:
        """Brain-clock micros since the run started."""
        return int((time.monotonic() - self._t0) * 1e6)

    async def row(self, kind: str, row: Mapping[str, Any]) -> None:
        """Write one row; optional fields that are None are dropped."""
        clean = {k: v for k, v in row.items() if v is not None}
        event = TraceEvent.model_validate({"run_id": self.run_id, "kind": kind, "row": clean})
        await self._sink.write(event)

    async def rows(self, kind: str, rows: Sequence[Mapping[str, Any]]) -> None:
        """Write several rows of one kind."""
        for r in rows:
            await self.row(kind, r)

    def close(self) -> None:
        """Close the trace file."""
        self._sink.close()
