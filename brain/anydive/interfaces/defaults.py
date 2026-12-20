"""W-1 defaults for the C-6 interfaces (A-1.6).

| Interface | Default here |
| --- | --- |
| Gate | ``AllowAllGate``: allows everything, never raises |
| Oracle | ``UnknownOracle``: always ``unknown`` |
| Router | ``ConfiguredRouter``: always the configured model for the role |
| TraceSink | ``JsonLinesTraceSink``: one JSON line per event |

Provider and Planner defaults are A-5's Anthropic adapter and Claude planner. Judge is not
called, Actor and VoiceFront are not present in W-1.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from anydive.interfaces.protocols import ExecutorSession
from anydive.interfaces.types import (
    Assertion,
    CheckResult,
    CheckVerdict,
    GateContext,
    GateDecision,
    GateVerdict,
    ModelChoice,
    PlannedCommand,
    StepContext,
)
from anydive.proto import TraceEvent

__all__ = ["AllowAllGate", "ConfiguredRouter", "JsonLinesTraceSink", "UnknownOracle"]


class AllowAllGate:
    """Gate that allows every command. Replaced by A-7's policy engine in W-2."""

    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        """Allow, with a reason naming this default."""
        return GateDecision(GateVerdict.ALLOW, "default gate allows everything (W-1)")


class UnknownOracle:
    """Oracle that never claims a result. Replaced by A-8's readback oracles in W-2."""

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        """Return unknown without touching the session."""
        return CheckResult(CheckVerdict.UNKNOWN, f"no oracle for {assertion.kind} (W-1)")


class ConfiguredRouter:
    """Router that always returns the configured model for the step's role.

    ``models`` maps a role to a ``provider:model`` reference, e.g. from
    ``anydive.config.Config``. Unknown roles fall back to ``planner``.
    """

    def __init__(self, models: Mapping[str, str]) -> None:
        if "planner" not in models:
            raise ValueError("ConfiguredRouter needs a planner model")
        self._models = dict(models)

    def choose(self, step: StepContext) -> ModelChoice:
        """Pure lookup; no network calls."""
        role = step.role if step.role in self._models else "planner"
        provider, _, model = self._models[role].partition(":")
        return ModelChoice(role=role, provider=provider, model=model)


class JsonLinesTraceSink:
    """TraceSink writing one ``TraceEvent`` per line to a file. Replaced by A-8's store in W-2.

    Lines are small and written synchronously with a flush, which takes well under a millisecond.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file: TextIO = path.open("a", encoding="utf-8")

    async def write(self, event: TraceEvent) -> None:
        """Append the event as one JSON line."""
        self._file.write(event.to_json() + "\n")
        self._file.flush()

    def close(self) -> None:
        """Close the file. Further writes raise ValueError."""
        self._file.close()
