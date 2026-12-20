"""Sink wrappers (A-8).

:class:`OneApprovalPerCommand` keeps exactly one C-7 ``approvals`` row per command. A surface
that answers ``ask`` itself (the CLI's terminal prompt) writes the row naming who decided
(``by`` = ``terminal`` or ``timeout``) before its gate returns; the loop then writes its own row
for the same denied command with ``by`` = ``policy``. The first row is the decision, so later
rows for the same command are dropped. Rows of other kinds pass through untouched.
"""

from __future__ import annotations

from anydive.interfaces import TraceSink
from anydive.proto import TraceEvent, TraceKind

__all__ = ["OneApprovalPerCommand"]


class OneApprovalPerCommand:
    """A ``TraceSink`` passing everything to ``inner`` except repeat approval rows."""

    def __init__(self, inner: TraceSink) -> None:
        self._inner = inner
        self._decided: set[str] = set()
        #: Approval rows dropped as repeats (for tests and diagnostics).
        self.dropped = 0

    async def write(self, event: TraceEvent) -> None:
        """Forward ``event`` unless it repeats an approval already written for its command."""
        if event.kind is TraceKind.APPROVAL:
            command_id = str(event.row.get("command_id"))
            if command_id in self._decided:
                self.dropped += 1
                return
            self._decided.add(command_id)
        await self._inner.write(event)
