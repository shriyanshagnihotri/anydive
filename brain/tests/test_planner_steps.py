"""A-6.8 StepPlanner: plan_steps through the loop, the chain report as its tool result."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.chain import ChainRunner, ChainTimings
from anydive.config import load_config
from anydive.loop import AgentLoop, Budgets, LoopTimings
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.planner.steps import StepPlanner
from anydive.proto import CaptureOptions, ImageFormat, TraceEvent, TraceKind

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, takeover_quiet_s=0.3)
QUICK = ChainTimings(check_s=0.3, poll_s=0.02, react_s=0.0)
FINISH = ("tf", "finish", {"outcome": "done", "reason": "finished"})
TREE = {
    "nodes": [
        {
            "role": "button",
            "name": "Next",
            "bounds": {"x": 100, "y": 100, "width": 80, "height": 30},
            "states": [],
        }
    ]
}
SCRIPT = {"readbacks": {"dom": TREE, "text": {"text": "Step 2 of 3"}}}


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-steps"))


class MemorySink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def kinds(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


def steps_call(*steps: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    return ("ps1", "plan_steps", {"steps": list(steps)})


async def run(url: str, planner: StepPlanner, sink: MemorySink, chain: ChainRunner | None) -> Any:
    loop = AgentLoop(
        planner,
        lambda: ExecutorClient(url, CAPTURE),
        trace=sink,
        budgets=Budgets(max_steps=6, max_minutes=1),
        timings=FAST,
        reconnect=ReconnectPolicy(attempts=3, base_delay_s=0.05),
        chain=chain,
    )
    return await asyncio.wait_for(loop.run("Go to step 2"), 30)


def tool_results(provider: ScriptedProvider, n: int) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for message in provider.requests[n].messages:
        content = message.get("content")
        if isinstance(content, list):
            blocks += [b for b in content if b.get("type") == "tool_result"]
    return blocks


def result_text(block: dict[str, Any]) -> str:
    content = block["content"]
    if isinstance(content, str):
        return content
    return " ".join(str(c.get("text", "")) for c in content)


async def test_plan_steps_runs_the_chain_and_reports_back(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(
            steps_call(
                {"action": "click", "target": "Next", "expect": {"text_visible": "Step 2"}},
            )
        ),
        turn(FINISH),
    )
    planner = StepPlanner(provider, "claude-sonnet-5-5", target="browser")
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path, SCRIPT) as url:
        report = await run(url, planner, sink, ChainRunner(timings=QUICK))
    assert str(report.outcome) == "success"
    assert planner.planned == [1]
    # plan_steps is offered next to the computer tools
    assert "plan_steps" in [t.get("name") for t in provider.requests[0].tools]
    block = next(b for b in tool_results(provider, 1) if b["tool_use_id"] == "ps1")
    assert "All 1 steps ran" in result_text(block)
    assert not block.get("is_error")
    # the chain's click went through the loop: traced as a command with a result row
    commands = [c for c in sink.kinds(TraceKind.COMMAND) if c["call_id"] == "plan_steps"]
    assert [c["type"] for c in commands] == ["click"]
    results = {r["id"]: r for r in sink.kinds(TraceKind.RESULT)}
    assert results[commands[0]["id"]]["status"] == "succeeded"


async def test_a_failed_check_goes_back_to_claude(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(
            steps_call(
                {"action": "click", "target": "Next", "expect": {"text_visible": "Receipt"}},
                {"action": "click", "target": "Next"},
            )
        ),
        turn(FINISH),
    )
    planner = StepPlanner(provider, "claude-sonnet-5-5", target="browser")
    async with mock_executor(mock_bin, tmp_path, SCRIPT) as url:
        await run(url, planner, MemorySink(), ChainRunner(timings=QUICK))
    block = next(b for b in tool_results(provider, 1) if b["tool_use_id"] == "ps1")
    text = result_text(block)
    assert "Stopped at step 1 (expect_failed)" in text and "Step 2 of 3" in text
    assert block.get("is_error")


async def test_invalid_plan_steps_is_an_error_result(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(steps_call({"action": "drag", "target": "Next"})), turn(FINISH)
    )
    planner = StepPlanner(provider, "claude-sonnet-5-5", target="browser")
    async with mock_executor(mock_bin, tmp_path, SCRIPT) as url:
        await run(url, planner, MemorySink(), ChainRunner(timings=QUICK))
    block = next(b for b in tool_results(provider, 1) if b["tool_use_id"] == "ps1")
    assert "invalid plan_steps call" in result_text(block)


async def test_without_a_chain_runner_the_steps_are_not_run(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(steps_call({"action": "click", "target": "Next"})), turn(FINISH)
    )
    planner = StepPlanner(provider, "claude-sonnet-5-5", target="browser")
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path, SCRIPT) as url:
        await run(url, planner, sink, None)
    block = next(b for b in tool_results(provider, 1) if b["tool_use_id"] == "ps1")
    assert "no executor" in result_text(block)
    assert not [c for c in sink.kinds(TraceKind.COMMAND) if c["call_id"] == "plan_steps"]


# --- config -----------------------------------------------------------------------------------


def test_executor_model_config(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text(
        '[loop]\nexecutor_model = "openrouter:qwen/qwen4-35b-a3b"\n'
    )
    env = {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "sk-ant-test-0000"}
    assert load_config(env).loop.executor_model is None  # no OpenRouter key: off
    cfg = load_config({**env, "OPENROUTER_API_KEY": "or"})
    ref = cfg.loop.executor_model
    assert ref is not None and str(ref) == "openrouter:qwen/qwen4-35b-a3b"
    (tmp_path / "anydive.toml").write_text("[loop]\n")
    assert load_config({**env, "OPENROUTER_API_KEY": "or"}).loop.executor_model is None
