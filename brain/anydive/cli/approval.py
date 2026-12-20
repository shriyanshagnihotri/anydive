"""Terminal approval prompt (A-10.6) for targets without an overlay (C-8 ``ask``).

The macOS target shows approval cards on its overlay; the browser target has none, so an
``ask`` there would wait for the executor's timeout and deny. :class:`ApprovingGate` wraps the
policy gate (A-7) and answers ``ask`` itself through an :class:`Approver`; the loop then sees
only allow or deny. :class:`TerminalApprover` asks on the controlling terminal; with no terminal,
:class:`NoTerminalApprover` denies at once and says why. No answer within the policy's
``approval_timeout_s`` is a deny (C-8). Screen text never reaches the prompt as an instruction.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, TextIO

from anydive.interfaces import Gate, GateContext, GateDecision, GateVerdict, PlannedCommand
from anydive.loop.narrate import label_for
from anydive.proto import CommandType

__all__ = [
    "ApprovalAnswer",
    "ApprovalRecorder",
    "ApprovalRequest",
    "Approver",
    "ApprovingGate",
    "NoTerminalApprover",
    "TerminalApprover",
]

#: Seconds to wait for an answer when the policy names no ``approval_timeout_s`` (C-8 default).
DEFAULT_TIMEOUT_S = 30.0
#: Why an ``ask`` is denied when stdin is not a terminal.
NO_TERMINAL = "no terminal to ask; use --approve none or a policy preapproval"


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """One command waiting for a human yes. ``summary`` never holds typed text."""

    run_id: str
    command_id: str
    action_class: str | None
    reason: str
    summary: str
    timeout_s: float


@dataclass(frozen=True, slots=True)
class ApprovalAnswer:
    """The human's decision. ``by`` names who answered: ``terminal``, ``timeout`` or
    ``unavailable``; ``detail`` says why when nobody could be asked."""

    allow: bool
    by: str
    detail: str = ""


class Approver(Protocol):
    """Collects a human decision (A-7.4 uses this when no overlay exists)."""

    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer: ...


#: Records an approval row (C-7 ``approvals``): command_id, class, decision, by.
ApprovalRecorder = Callable[[ApprovalRequest, ApprovalAnswer, int, int], Awaitable[None]]


class ApprovingGate:
    """A C-6 Gate that answers the inner gate's ``ask`` through an :class:`Approver`."""

    def __init__(
        self,
        inner: Gate,
        approver: Approver,
        *,
        timeout_s: float | None = None,
        record: ApprovalRecorder | None = None,
        on_answer: Callable[[ApprovalRequest, ApprovalAnswer], None] | None = None,
    ) -> None:
        self._inner = inner
        self._approver = approver
        self._timeout = timeout_s
        self._record = record
        self._on_answer = on_answer

    @property
    def timeout_s(self) -> float:
        """The explicit timeout, else the policy's ``approval_timeout_s``, else 30 s."""
        if self._timeout is not None:
            return self._timeout
        configured = getattr(self.policy, "approval_timeout_s", None)
        if isinstance(configured, int | float) and configured > 0:
            return float(configured)
        return DEFAULT_TIMEOUT_S

    @property
    def policy(self) -> object | None:
        """The inner gate's C-8 policy (A-7), so the run applies its budgets and hard rules."""
        return getattr(self._inner, "policy", None)

    def probes(self, command_type: CommandType) -> bool:
        """Whether the inner gate reads the target first; the loop then defers the announce."""
        probes = getattr(self._inner, "probes", None)
        return callable(probes) and bool(probes(command_type))

    def drain_model_calls(self) -> list[object]:
        """The inner gate's model calls (A-7.3 risk check), for the trace and the budget."""
        drain = getattr(self._inner, "drain_model_calls", None)
        calls = drain() if callable(drain) else None
        return calls if isinstance(calls, list) else []

    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        """Pass allow and deny through; turn ask into the human's allow or deny."""
        decision = await self._inner.review(cmd, ctx)
        if decision.verdict is not GateVerdict.ASK or ctx.mode != "interactive":
            return decision
        request = ApprovalRequest(
            run_id=ctx.run_id,
            command_id=cmd.command.id,
            action_class=decision.action_class,
            reason=decision.reason,
            summary=label_for(cmd.note, cmd.command, []) or str(cmd.command.type),
            timeout_s=self.timeout_s,
        )
        asked = time.monotonic_ns() // 1000
        try:
            answer = await self._approver.approve(request)
        except Exception:  # a broken prompt is a deny, never an allow
            answer = ApprovalAnswer(allow=False, by="timeout")
        if self._record is not None:
            await self._record(request, answer, asked, time.monotonic_ns() // 1000)
        if self._on_answer is not None:
            self._on_answer(request, answer)
        verdict = GateVerdict.ALLOW if answer.allow else GateVerdict.DENY
        why = "approved" if answer.allow else "denied"
        detail = f"{answer.detail} ({decision.reason})" if answer.detail else decision.reason
        return GateDecision(verdict, f"{why} by {answer.by}: {detail}", decision.action_class)


class NoTerminalApprover:
    """Denies every ``ask`` at once because stdin is not a terminal (fail closed, C-8)."""

    def __init__(self, out: TextIO | None = None) -> None:
        self._out = out or sys.stderr

    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer:
        """Deny, and say why on stderr."""
        what = request.action_class or "action"
        self._out.write(
            f"\n  approval needed: {what}: {request.summary}\n  denied: {NO_TERMINAL}\n"
        )
        self._out.flush()
        return ApprovalAnswer(allow=False, by="unavailable", detail=NO_TERMINAL)


class TerminalApprover:
    """Asks ``Approve? [y/N]`` on a terminal and reads one line, with a timeout."""

    def __init__(self, stdin: TextIO | None = None, out: TextIO | None = None) -> None:
        self._in = stdin or sys.stdin
        self._out = out or sys.stderr
        self._lock = asyncio.Lock()

    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer:
        """Prompt once; ``y`` or ``yes`` allows, anything else or the timeout denies."""
        async with self._lock:  # one prompt at a time
            what = request.action_class or "action"
            self._out.write(
                f"\n  approval needed: {what}: {request.summary}\n"
                f"  reason: {request.reason}\n"
                f"  Approve? [y/N] ({int(request.timeout_s)} s) "
            )
            self._out.flush()
            try:
                line = await asyncio.wait_for(self._readline(), request.timeout_s)
            except TimeoutError:
                self._out.write("\n  no answer: denied\n")
                return ApprovalAnswer(allow=False, by="timeout")
            allow = line.strip().lower() in ("y", "yes")
            self._out.write(f"  {'approved' if allow else 'denied'}\n")
            return ApprovalAnswer(allow=allow, by="terminal")

    async def _readline(self) -> str:
        loop = asyncio.get_running_loop()
        try:
            fd = self._in.fileno()
        except (AttributeError, OSError, ValueError):
            return self._in.readline()  # test streams
        future: asyncio.Future[str] = loop.create_future()

        def ready() -> None:
            if not future.done():
                future.set_result(self._in.readline())

        loop.add_reader(fd, ready)
        try:
            return await future
        finally:
            with contextlib.suppress(Exception):
                loop.remove_reader(fd)
