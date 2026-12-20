"""Non-blocking C-7 trace writing for the loop (A-5.6).

The loop must never wait on the trace, so rows go into a queue that one background task drains
into the ``TraceSink``. A failing sink is logged once and then ignored; it never stops a run.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

from anydive.interfaces import TraceSink
from anydive.proto import TraceEvent, TraceKind

__all__ = ["TraceWriter"]

log = logging.getLogger(__name__)


class TraceWriter:
    """Queue C-7 rows for one run and write them in the background."""

    def __init__(self, sink: TraceSink | None, run_id: str) -> None:
        self.run_id = run_id
        self._sink = sink
        self._queue: asyncio.Queue[TraceEvent | None] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._failed = False

    def start(self) -> None:
        """Start the background writer (needs a running event loop)."""
        if self._sink is not None and self._task is None:
            self._task = asyncio.create_task(self._drain(), name="anydive-trace")

    def emit(self, kind: TraceKind, row: dict[str, Any]) -> None:
        """Queue one row. Never blocks and never raises."""
        if self._sink is None or self._failed:
            return
        try:
            self._queue.put_nowait(TraceEvent(run_id=self.run_id, kind=kind, row=row))
        except ValueError as exc:  # pydantic validation of an inconsistent row
            log.warning("dropping a %s trace row: %s", kind, exc)

    def event(self, at_us: int, kind: str, **detail: Any) -> None:
        """Queue one ``events`` row (takeover, resume, stop, error)."""
        self.emit(
            TraceKind.EVENT,
            {"at_us": at_us, "kind": kind, "detail_json": json.dumps(detail, default=str)},
        )

    async def aclose(self, drain_s: float = 5.0) -> None:
        """Write what is queued (up to ``drain_s``), then stop."""
        if self._task is None:
            return
        self._queue.put_nowait(None)
        try:
            await asyncio.wait_for(asyncio.shield(self._task), drain_s)
        except TimeoutError:
            log.warning("trace writer did not drain in %.1f s", drain_s)
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None

    async def _drain(self) -> None:
        assert self._sink is not None
        while (item := await self._queue.get()) is not None:
            if self._failed:
                continue
            try:
                await self._sink.write(item)
            except Exception:  # the trace must never stop a run
                log.exception("trace sink failed; further rows are dropped")
                self._failed = True
