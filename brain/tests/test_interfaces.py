"""Tests for the C-6 W-1 defaults (A-1.6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from anydive.interfaces import (
    AllowAllGate,
    Assertion,
    CheckVerdict,
    ConfiguredRouter,
    ExecutorSession,
    Gate,
    GateContext,
    GateVerdict,
    JsonLinesTraceSink,
    Oracle,
    PlannedCommand,
    Router,
    StepContext,
    TraceSink,
    UnknownOracle,
)
from anydive.proto import (
    Command,
    CommandState,
    CommandType,
    EventRow,
    FrameBody,
    InspectArgs,
    ReadbackBody,
    ResultBody,
    TraceEvent,
    TraceKind,
)


class _NoSession:
    """An ExecutorSession that fails if anyone acts through it."""

    def latest_frame(self) -> FrameBody | None:
        return None

    async def run(self, command: Command) -> ResultBody:
        raise AssertionError("oracle must never act")

    async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> ReadbackBody:
        raise AssertionError("default oracle must not inspect")


def _cmd() -> PlannedCommand:
    return PlannedCommand(
        Command(
            id="c-1",
            batch="b-1",
            revision=1,
            state=CommandState.READY,
            type=CommandType.TEXT,
            args={"text": "hi"},
        )
    )


async def test_allow_all_gate_allows() -> None:
    gate: Gate = AllowAllGate()
    decision = await gate.review(_cmd(), GateContext(run_id="r-1"))
    assert decision.verdict is GateVerdict.ALLOW
    assert decision.reason


async def test_unknown_oracle_never_acts() -> None:
    oracle: Oracle = UnknownOracle()
    session: ExecutorSession = _NoSession()
    result = await oracle.check(Assertion("text_visible", {"text": "Saved"}), session)
    assert result.verdict is CheckVerdict.UNKNOWN


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("planner", "anthropic:claude-sonnet-5-5"),
        ("gate", "anthropic:claude-haiku-5-5"),
        ("judge", "anthropic:claude-sonnet-5-5"),
    ],
)
def test_configured_router(role: str, expected: str) -> None:
    router: Router = ConfiguredRouter(
        {"planner": "anthropic:claude-sonnet-5-5", "gate": "anthropic:claude-haiku-5-5"}
    )
    choice = router.choose(StepContext(role=role, step=1, revision=1))
    assert choice.ref == expected


def test_configured_router_needs_planner() -> None:
    with pytest.raises(ValueError, match="planner"):
        ConfiguredRouter({"gate": "anthropic:x"})


async def test_json_lines_trace_sink(tmp_path: Path) -> None:
    path = tmp_path / "runs" / "r-1" / "trace.jsonl"
    sink = JsonLinesTraceSink(path)
    typed: TraceSink = sink
    for i in range(2):
        await typed.write(
            TraceEvent(
                run_id="r-1",
                kind=TraceKind.EVENT,
                row={"at_us": i, "kind": "stop", "detail_json": "{}"},
            )
        )
    sink.close()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["row"]["at_us"] for x in lines] == [0, 1]
    row = TraceEvent.model_validate_json(lines[0]).decode_row()
    assert isinstance(row, EventRow)
    assert row.kind == "stop"
