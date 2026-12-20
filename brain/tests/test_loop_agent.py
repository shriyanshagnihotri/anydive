"""Integration tests for the agent loop against A-1's mock executor (A-5.4, A-5.6).

The model is scripted (no network); the executor is the real mock with injected faults:
``stale_frame``, takeover, slow commands (loop-side timeout) and disconnect.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.interfaces import (
    Assertion,
    CheckResult,
    ExecutorSession,
    GateContext,
    GateDecision,
    GateVerdict,
    ModelEvent,
    ModelRequest,
    PlannedCommand,
)
from anydive.interfaces.types import CheckVerdict
from anydive.judge import JudgeCall
from anydive.loop import AgentLoop, Budgets, LoopTimings, RunOutcome
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.planner.claude import ClaudePlanner
from anydive.planner.results import HALT_TEXT
from anydive.proto import CaptureOptions, CommandType, ImageFormat, TraceEvent, TraceKind
from anydive.proto import RunOutcome as Outcome

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, takeover_quiet_s=0.3)
FINISH = ("tf", "finish", {"outcome": "done", "reason": "finished"})


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-loop"))


class MemorySink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def kinds(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


async def run(
    url: str,
    provider: Any,
    *,
    sink: MemorySink | None = None,
    budgets: Budgets | None = None,
    assertions: tuple[Assertion, ...] = (),
    **kw: Any,
) -> tuple[RunOutcome, AgentLoop]:
    planner = ClaudePlanner(provider, "scripted")
    loop = AgentLoop(
        planner,
        lambda: ExecutorClient(url, CAPTURE),
        trace=sink,
        budgets=budgets or Budgets(max_steps=10, max_minutes=1),
        timings=FAST,
        reconnect=ReconnectPolicy(attempts=3, base_delay_s=0.05),
        **kw,
    )
    outcome = await asyncio.wait_for(loop.run("Type hello", assertions), 30)
    return outcome, loop


def results_text(provider: ScriptedProvider, request: int) -> list[Any]:
    blocks = provider.requests[request].messages[-1]["content"]
    return [b.get("content") for b in blocks if b.get("type") == "tool_result"]


async def test_batch_then_finish_succeeds_with_trace_and_metrics(
    mock_bin: Path, tmp_path: Path
) -> None:
    provider = ScriptedProvider(
        turn(
            ("t1", "left_click", {"coordinate": [640, 400]}),
            ("t2", "type", {"text": "hello"}),
            ("t3", "key", {"text": "Return"}),
        ),
        turn(FINISH),
    )
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, _ = await run(url, provider, sink=sink)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert outcome.reason == "finished"
    assert outcome.steps == 2
    assert not outcome.verified
    assert results_text(provider, 1) == ["OK", "OK", "OK"]
    assert outcome.metrics.actions_per_burst == (3,)
    assert outcome.first_action_ms is not None and outcome.first_action_ms >= 0
    assert outcome.metrics.model_calls == 2
    commands = sink.kinds(TraceKind.COMMAND)
    assert [c["type"] for c in commands] == ["click", "text", "press", "stop"]
    assert all(c["announced_us"] is not None for c in commands)
    assert len(sink.kinds(TraceKind.RESULT)) == 4
    runs = sink.kinds(TraceKind.RUN)
    assert [r["outcome"] for r in runs] == ["running", "success"]
    assert sink.kinds(TraceKind.INSTRUCTION)[0]["text"] == "Type hello"
    assert sink.kinds(TraceKind.FRAME)
    assert len(sink.kinds(TraceKind.MODEL_CALL)) == 2


class _SlowFirstTurn(ScriptedProvider):
    """Answers the first request only after ``delay`` s, as a slow model would."""

    def __init__(self, delay: float, *turns: Any) -> None:
        super().__init__(*turns)
        self.delay = delay

    async def stream(self, request: Any) -> AsyncIterator[Any]:
        if not self.requests:
            await asyncio.sleep(self.delay)
        return await super().stream(request)


async def test_stale_frame_is_reported_and_the_run_recovers(mock_bin: Path, tmp_path: Path) -> None:
    # The screen changes at the click while the model is still thinking about the old frame:
    # not the batch's own change (RFC 0010), so the click is stale and the batch halts.
    region = {"x": 600, "y": 360, "width": 80, "height": 80}
    script = {"triggers": [{"on": {"after_ms": 400}, "do": [{"op": "change", "region": region}]}]}
    provider = _SlowFirstTurn(
        1.2,
        turn(
            ("t1", "left_click", {"coordinate": [640, 400]}),
            ("t2", "type", {"text": "x"}),
        ),
        turn(FINISH),
    )
    async with mock_executor(mock_bin, tmp_path, script) as url:
        outcome, _ = await run(url, provider)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    texts = results_text(provider, 1)
    assert "stale_frame" in texts[0]
    assert texts[1] == HALT_TEXT
    assert outcome.metrics.stale_rejections == 1


async def test_own_batch_change_is_not_stale(mock_bin: Path, tmp_path: Path) -> None:
    # The batch's own first command changes where its second one clicks (RFC 0010).
    region = {"x": 600, "y": 360, "width": 80, "height": 80}
    script = {
        "triggers": [
            {
                "on": {"command": "a00001", "phase": "finish"},
                "do": [{"op": "change", "region": region}],
            }
        ]
    }
    provider = ScriptedProvider(
        turn(
            ("t1", "wait", {"duration": 0.05}),
            ("t2", "left_click", {"coordinate": [640, 400]}),
            ("t3", "type", {"text": "x"}),
        ),
        turn(FINISH),
    )
    async with mock_executor(mock_bin, tmp_path, script) as url:
        outcome, _ = await run(url, provider)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert results_text(provider, 1) == ["OK", "OK", "OK"]
    assert outcome.metrics.stale_rejections == 0


async def test_takeover_cancels_the_turn_and_resumes_with_a_new_revision(
    mock_bin: Path, tmp_path: Path
) -> None:
    script = {
        "triggers": [{"on": {"command": "a00001", "phase": "start"}, "do": [{"op": "takeover"}]}]
    }
    provider = ScriptedProvider(
        turn(("t1", "wait", {"duration": 1}), ("t2", "type", {"text": "x"})),
        turn(FINISH),
    )
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path, script) as url:
        outcome, _ = await run(url, provider, sink=sink)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert outcome.takeovers == 1
    assert outcome.revision == 2
    first = provider.requests[1].messages
    assert len(first) == 1  # a new epoch after the takeover
    assert "took control" in str(first[0]["content"])
    kinds = [e["kind"] for e in sink.kinds(TraceKind.EVENT)]
    assert kinds[:2] == ["takeover", "resume"]


async def test_stop_key_aborts(mock_bin: Path, tmp_path: Path) -> None:
    script = {
        "triggers": [
            {
                "on": {"command": "a00001", "phase": "start"},
                "do": [{"op": "takeover", "kind": "stop_key"}],
            }
        ]
    }
    provider = ScriptedProvider(turn(("t1", "wait", {"duration": 1})), turn(FINISH))
    async with mock_executor(mock_bin, tmp_path, script) as url:
        outcome, _ = await run(url, provider)
    assert outcome.outcome is Outcome.ABORTED
    assert "stop key" in outcome.reason


async def test_slow_command_times_out_on_the_loop_side_and_the_run_continues(
    mock_bin: Path, tmp_path: Path
) -> None:
    script = {"triggers": [{"on": {"command": "a00001"}, "do": [{"op": "delay", "ms": 1500}]}]}
    provider = ScriptedProvider(turn(("t1", "type", {"text": "x"})), turn(FINISH))
    planner_timings = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=0.3)
    async with mock_executor(mock_bin, tmp_path, script) as url:
        planner = ClaudePlanner(provider, "scripted")
        loop = AgentLoop(planner, lambda: ExecutorClient(url, CAPTURE), timings=planner_timings)
        outcome = await asyncio.wait_for(loop.run("Type"), 30)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert "no result" in results_text(provider, 1)[0]


async def test_disconnect_reconnects_and_starts_a_new_epoch(mock_bin: Path, tmp_path: Path) -> None:
    script = {"triggers": [{"on": {"command": "a00001"}, "do": [{"op": "disconnect"}]}]}
    provider = ScriptedProvider(turn(("t1", "wait", {"duration": 0.2})), turn(FINISH))
    async with mock_executor(mock_bin, tmp_path, script) as url:
        outcome, _ = await run(url, provider)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert outcome.reconnects == 1
    assert len(provider.requests[1].messages) == 1
    assert "connection" in str(provider.requests[1].messages[0]["content"])


class SlowProvider(ScriptedProvider):
    """Waits before streaming its first turn, so an instruction can arrive mid-call."""

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        events = await super().stream(request)
        first = len(self.requests) == 1

        async def gen() -> AsyncIterator[ModelEvent]:
            if first:
                await asyncio.sleep(5)
            async for event in events:
                yield event

        return gen()


async def test_new_instruction_cancels_the_turn_and_raises_the_revision(
    mock_bin: Path, tmp_path: Path
) -> None:
    provider = SlowProvider(turn(("t1", "type", {"text": "old"})), turn(FINISH))
    async with mock_executor(mock_bin, tmp_path) as url:
        planner = ClaudePlanner(provider, "scripted")
        loop = AgentLoop(planner, lambda: ExecutorClient(url, CAPTURE), timings=FAST)
        task = asyncio.create_task(loop.run("Type old"))
        await asyncio.sleep(0.5)
        loop.instruct("Type new instead")
        outcome = await asyncio.wait_for(task, 30)
    assert outcome.outcome is Outcome.SUCCESS, outcome
    assert outcome.revision == 2
    second = provider.requests[1].messages
    assert second[0]["content"][0]["text"] == "Task: Type new instead"


async def test_step_budget_aborts(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(*(turn((f"t{i}", "wait", {"duration": 0.01})) for i in range(5)))
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, _ = await run(url, provider, budgets=Budgets(max_steps=2))
    assert outcome.outcome is Outcome.ABORTED
    assert "step budget" in outcome.reason
    assert outcome.steps == 2


class DenyText:
    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        if cmd.command.type is CommandType.TEXT:
            return GateDecision(GateVerdict.DENY, "no typing", "send_message")
        return GateDecision(GateVerdict.ALLOW, "ok")


class PassOracle:
    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        return CheckResult(CheckVerdict.PASS, "ok")


async def test_gate_deny_withdraws_and_oracle_verifies(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(("t1", "type", {"text": "secret"}), ("t2", "key", {"text": "Return"})),
        turn(FINISH),
    )
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, _ = await run(
            url,
            provider,
            sink=sink,
            gate=DenyText(),
            oracle=PassOracle(),
            assertions=(Assertion("text_visible", {"text": "hello"}),),
        )
    assert outcome.success and outcome.verified
    texts = results_text(provider, 1)
    assert "withdrawn" in texts[0]
    assert texts[1] == HALT_TEXT
    assert sink.kinds(TraceKind.APPROVAL)[0]["decision"] == "deny"
    assert sink.kinds(TraceKind.CHECK)[0]["verdict"] == "pass"


class JudgingOracle:
    """Passes every check and reports one judge call per check, like JudgedOracle."""

    def __init__(self) -> None:
        self._pending: list[JudgeCall] = []

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        self._pending.append(
            JudgeCall("openrouter", "typesafe/jev-1.16", 0, 2_000_000, 1500, 0, 1, 3.2e-05)
        )
        return CheckResult(CheckVerdict.PASS, "judged")

    def drain_model_calls(self) -> list[JudgeCall]:
        calls, self._pending = self._pending, []
        return calls


async def test_judge_calls_are_traced_and_billed(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(turn(FINISH))
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, _ = await run(
            url,
            provider,
            sink=sink,
            oracle=JudgingOracle(),
            assertions=(
                Assertion("text_visible", {"text": "a"}),
                Assertion("text_visible", {"text": "b"}),
            ),
        )
    assert outcome.success and outcome.verified
    judged = [r for r in sink.kinds(TraceKind.MODEL_CALL) if r["role"] == "judge"]
    assert [r["call_id"] for r in judged] == [f"{outcome.run_id}-j1", f"{outcome.run_id}-j2"]
    assert judged[0]["provider"] == "openrouter" and judged[0]["model"] == "typesafe/jev-1.16"
    assert judged[0]["input_tokens"] == 1500 and judged[0]["cost_usd"] == 3.2e-05
    assert outcome.metrics.model_calls == 3
    assert outcome.metrics.cost_usd >= 6.4e-05


async def test_unreachable_executor_is_an_error_outcome() -> None:
    provider = ScriptedProvider()
    planner = ClaudePlanner(provider, "scripted")
    loop = AgentLoop(
        planner,
        lambda: ExecutorClient("ws://127.0.0.1:9/v0/session", CAPTURE, open_timeout=0.2),
        reconnect=ReconnectPolicy(attempts=1, base_delay_s=0.01),
    )
    outcome = await loop.run("x")
    assert outcome.outcome is Outcome.ERROR
