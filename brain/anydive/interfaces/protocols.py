"""The C-6 brain interfaces, exactly as in docs/handover/contracts.md.

These Protocols are the seams between agents. ``ExecutorSession`` is the brain-side handle on
one C-1 session that oracles and actors read through; the loop (A-5) implements it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol

from anydive.interfaces.types import (
    ActorReport,
    Assertion,
    Budget,
    CheckResult,
    Claim,
    Evidence,
    GateContext,
    GateDecision,
    InstructionEvent,
    Intent,
    ModelChoice,
    ModelEvent,
    ModelRequest,
    Observation,
    PlannedCommand,
    StepContext,
    TaskState,
    Verdict,
)
from anydive.proto import Command, FrameBody, InspectArgs, ReadbackBody, ResultBody, TraceEvent

__all__ = [
    "Actor",
    "ExecutorSession",
    "Gate",
    "Judge",
    "Oracle",
    "Planner",
    "Provider",
    "Router",
    "TraceSink",
    "VoiceFront",
]


class ExecutorSession(Protocol):
    """Brain-side view of a live C-1 session."""

    def latest_frame(self) -> FrameBody | None:
        """The newest frame received, or None before the first one."""
        ...

    async def run(self, command: Command) -> ResultBody:
        """Send a ready command and wait for its result."""
        ...

    async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> ReadbackBody:
        """Run an inspect command and return its readback. Never changes the target."""
        ...


class Provider(Protocol):
    """Normalises streaming, tool calls, token counts and errors of one model vendor."""

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]: ...


class Planner(Protocol):
    """Yields each command the moment it is complete. Must stop cleanly when cancelled."""

    def plan(self, obs: Observation, task: TaskState) -> AsyncIterator[PlannedCommand]: ...


class Router(Protocol):
    """Pure function of the step context. No network calls."""

    def choose(self, step: StepContext) -> ModelChoice: ...


class Gate(Protocol):
    """Returns allow, ask or deny with a reason. Never raises."""

    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision: ...


class Oracle(Protocol):
    """Reads through inspect. Never acts."""

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult: ...


class Judge(Protocol):
    """A different model family than the planner when one is configured."""

    async def judge(self, claim: Claim, evidence: Evidence) -> Verdict: ...


class Actor(Protocol):
    """One short intent, a step budget, a deadline."""

    async def act(
        self, intent: Intent, session: ExecutorSession, budget: Budget
    ) -> ActorReport: ...


class VoiceFront(Protocol):
    """Produces instruction and revision events only."""

    def instructions(self) -> AsyncIterator[InstructionEvent]: ...


class TraceSink(Protocol):
    """Never blocks the loop for more than a few milliseconds."""

    async def write(self, event: TraceEvent) -> None: ...
