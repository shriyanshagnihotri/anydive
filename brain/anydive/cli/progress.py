"""Live run output from the C-7 rows the loop already writes (A-10.1).

The loop writes every command, result, model call, approval and check to its ``TraceSink``.
:class:`TeeSink` persists them and hands each one to listeners; :class:`LivePrinter` turns them
into short lines: the current step, the planner role and model, the last result and approvals.
Typed text is never printed, only its length.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Sequence
from typing import Any, TextIO

from anydive.interfaces import TraceSink
from anydive.loop.narrate import label_for
from anydive.proto import Command, CommandState, CommandType, TraceEvent, TraceKind

__all__ = ["Listener", "LivePrinter", "TeeSink", "command_label"]

Listener = Callable[[TraceEvent], None]


class TeeSink:
    """A TraceSink that writes to ``sinks`` and then calls ``listeners``. Listeners never raise
    into the loop: a failing listener is dropped."""

    def __init__(self, sinks: Sequence[TraceSink], listeners: Sequence[Listener] = ()) -> None:
        self._sinks = list(sinks)
        self._listeners = list(listeners)

    async def write(self, event: TraceEvent) -> None:
        """Persist, then notify."""
        for sink in self._sinks:
            await sink.write(event)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                self._listeners.remove(listener)


def command_label(row: dict[str, Any]) -> str:
    """A short caption for a ``commands`` row, without typed text."""
    try:
        args = json.loads(str(row.get("args_json") or "{}"))
        command = Command(
            id=str(row.get("id", "c")),
            batch=str(row.get("batch", "b")),
            revision=int(row.get("revision", 0)),
            state=CommandState.READY,
            type=CommandType(str(row.get("type"))),
            args=args if isinstance(args, dict) else None,
        )
    except ValueError:
        return str(row.get("type", "?"))
    return label_for("", command, []) or str(command.type)


class LivePrinter:
    """Prints one line per step, result, model call, approval and check."""

    def __init__(self, out: TextIO | None = None, *, color: bool | None = None) -> None:
        self._out = out or sys.stderr
        self._color = self._out.isatty() if color is None else color
        self.step = 0
        self._types: dict[str, str] = {}

    def _paint(self, text: str, code: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self._color else text

    def _line(self, text: str) -> None:
        self._out.write(text + "\n")
        self._out.flush()

    def __call__(self, event: TraceEvent) -> None:
        """Render one row."""
        row = event.row
        kind = event.kind
        if kind is TraceKind.INSTRUCTION:
            rev = row.get("revision")
            self._line(self._paint(f"instruction r{rev} ({row.get('source', 'text')})", "1"))
        elif kind is TraceKind.MODEL_CALL:
            self._model_call(row)
        elif kind is TraceKind.COMMAND:
            self.step += 1
            self._types[str(row.get("id"))] = str(row.get("type"))
            self._line(f"step {self.step:>3}  {command_label(row)}")
        elif kind is TraceKind.RESULT:
            self._result(row)
        elif kind is TraceKind.APPROVAL:
            decision = str(row.get("decision", "?"))
            code = "32" if decision == "allow" else "31"
            text = f"  approval {row.get('class', '')}: {decision} by {row.get('by', '?')}"
            self._line(self._paint(text, code))
        elif kind is TraceKind.CHECK:
            verdict = str(row.get("verdict", "?"))
            code = {"pass": "32", "fail": "31"}.get(verdict, "33")
            self._line(self._paint(f"check {row.get('kind', '')}: {verdict}", code))
        elif kind is TraceKind.EVENT:
            self._line(self._paint(f"event {row.get('kind', '')}", "33"))

    def _model_call(self, row: dict[str, Any]) -> None:
        started, done = row.get("started_us"), row.get("finished_us")
        took = f" {(done - started) / 1e6:.1f} s" if isinstance(started, int) and done else ""
        cost = row.get("cost_usd")
        price = f" ${cost:.4f}" if isinstance(cost, int | float) else ""
        error = f" error: {row['error']}" if row.get("error") else ""
        text = f"  {row.get('role', 'planner')} {row.get('provider')}:{row.get('model')}"
        self._line(self._paint(text + took + price + error, "2"))

    def _result(self, row: dict[str, Any]) -> None:
        status = str(row.get("status", "?"))
        if status == "succeeded":
            started, done = row.get("started_us"), row.get("finished_us")
            ms = f" {(done - started) / 1000:.0f} ms" if isinstance(started, int) and done else ""
            self._line(self._paint(f"    ok{ms}", "32"))
            return
        code = row.get("error_code")
        self._line(self._paint(f"    {status}" + (f" ({code})" if code else ""), "31"))
