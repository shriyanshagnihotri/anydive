"""A-6.7 easy-step routing: loop hints, RoutedPlanner hand-off, the routed model in the trace."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.config import ConfigError, load_config
from anydive.interfaces import ModelEvent, ModelEventKind
from anydive.loop import AgentLoop, Budgets, LoopTimings
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.planner.claude import ClaudePlanner
from anydive.planner.routed import FastStepPlanner, RoutedPlanner
from anydive.proto import CaptureOptions, ImageFormat, TraceEvent, TraceKind
from anydive.providers.registry import load_registry
from anydive.router import RuleRouter

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, takeover_quiet_s=0.3)
CLAUDE = "anthropic:claude-sonnet-5-5"
QWEN = "openrouter:qwen/qwen4-35b-a3b"
CLICK = ("t1", "left_click", {"coordinate": [640, 400]})
FINISH = ("tf", "finish", {"outcome": "done", "reason": "finished"})


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-routed"))


class MemorySink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def kinds(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


def routed(strong: ScriptedProvider, fast: ScriptedProvider) -> RoutedPlanner:
    return RoutedPlanner(
        ClaudePlanner(strong, "claude-sonnet-5-5"),
        FastStepPlanner(fast, "qwen/qwen4-35b-a3b", coords="norm1000"),
    )


async def run(url: str, planner: RoutedPlanner, sink: MemorySink, **kw: Any) -> Any:
    loop = AgentLoop(
        planner,
        lambda: ExecutorClient(url, CAPTURE),
        router=RuleRouter(
            {"planner": CLAUDE, "easy": QWEN},
            load_registry(Path("/nonexistent")),
            easy_any_provider=True,
        ),
        trace=sink,
        budgets=Budgets(max_steps=8, max_minutes=1),
        timings=FAST,
        reconnect=ReconnectPolicy(attempts=3, base_delay_s=0.05),
        **kw,
    )
    return await asyncio.wait_for(loop.run("Click the button, then type hi"), 30)


async def test_easy_step_goes_to_the_fast_model_and_back(mock_bin: Path, tmp_path: Path) -> None:
    strong = ScriptedProvider(turn(CLICK), turn(FINISH))
    fast = ScriptedProvider(
        turn(
            ("q1", "left_click", {"coordinate": [500, 500], "target": "Name"}),
            ("q2", "type", {"text": "hi"}),
            ("q3", "key", {"text": "Return"}),  # over FAST_MAX_CALLS: dropped
        )
    )
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await run(url, routed(strong, fast), sink, route_easy=True)
    assert outcome.success, outcome
    calls = sink.kinds(TraceKind.MODEL_CALL)
    assert [(c["role"], c["provider"], c["model"]) for c in calls] == [
        ("planner", "anthropic", "claude-sonnet-5-5"),
        ("easy", "openrouter", "qwen/qwen4-35b-a3b"),
        ("planner", "anthropic", "claude-sonnet-5-5"),
    ]
    types = [c["type"] for c in sink.kinds(TraceKind.COMMAND)]
    assert types == ["click", "click", "text", "stop"]
    # The fast model starts fresh with the progress so far and only the fast tools.
    (fast_req,) = fast.requests
    assert {t["name"] for t in fast_req.tools} == {"left_click", "type", "key"}
    first = " ".join(b.get("text", "") for b in fast_req.messages[0]["content"])
    assert "left_click -> ok" in first
    # Claude gets its own click's result back, plus what the helper did.
    blocks = strong.requests[1].messages[-1]["content"]
    assert any(b.get("type") == "tool_result" and b.get("tool_use_id") == "t1" for b in blocks)
    note = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    assert "helper" in note and "left_click 'Name' -> ok; type 'hi' -> ok" in note


async def test_no_routing_without_route_easy(mock_bin: Path, tmp_path: Path) -> None:
    strong = ScriptedProvider(turn(CLICK), turn(FINISH))
    fast = ScriptedProvider()
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await run(url, routed(strong, fast), sink)
    assert outcome.success
    assert {c["role"] for c in sink.kinds(TraceKind.MODEL_CALL)} == {"planner"}
    assert not fast.requests


async def test_a_handoff_or_an_unknown_tool_returns_to_claude(
    mock_bin: Path, tmp_path: Path
) -> None:
    strong = ScriptedProvider(turn(CLICK), turn(CLICK), turn(FINISH))
    handoff = [
        ModelEvent(ModelEventKind.TEXT, text="HANDOFF"),
        *turn()[-1:],
    ]
    fast = ScriptedProvider(handoff, turn(FINISH))
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await run(url, routed(strong, fast), sink, route_easy=True)
    assert outcome.success, outcome
    roles = [c["role"] for c in sink.kinds(TraceKind.MODEL_CALL)]
    # planner click, easy hands off, planner click, easy offers finish (dropped), planner finish
    assert roles == ["planner", "easy", "planner", "easy", "planner"]
    assert [c["type"] for c in sink.kinds(TraceKind.COMMAND)] == ["click", "click", "stop"]


async def test_fast_step_must_name_its_click_and_only_type_or_key_after_it(
    mock_bin: Path, tmp_path: Path
) -> None:
    strong = ScriptedProvider(turn(CLICK), turn(CLICK), turn(FINISH))
    fast = ScriptedProvider(
        turn(("q1", "left_click", {"coordinate": [500, 500]})),  # no target: refused
        turn(
            ("q2", "left_click", {"coordinate": [500, 500], "target": "OK"}),
            ("q3", "left_click", {"coordinate": [600, 500], "target": "Next"}),  # dropped
        ),
    )
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await run(url, routed(strong, fast), sink, route_easy=True)
    assert outcome.success, outcome
    rows = sink.kinds(TraceKind.COMMAND)
    sent = [c["type"] for c in rows if c["ready_us"] is not None]
    assert sent == ["click", "click", "click", "stop"]
    # the refused click is traced too, with no ready time (G-2: every command has a row)
    assert [c["type"] for c in rows if c["ready_us"] is None] == ["click"]


def test_route_easy_config(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text("[loop]\nroute_easy = true\n")
    env = {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "sk-a"}
    assert load_config(env).loop.route_easy
    assert not load_config({**env, "ANYDIVE_HOME": str(tmp_path / "none")}).loop.route_easy
    (tmp_path / "anydive.toml").write_text('[loop]\nroute_easy = "yes"\n')
    with pytest.raises(ConfigError):
        load_config(env)


async def test_wait_and_screenshot_then_fast_step_then_claude_acts(
    mock_bin: Path, tmp_path: Path
) -> None:
    strong = ScriptedProvider(
        turn(CLICK, ("w1", "wait", {"duration": 1}), ("s1", "screenshot", {})),
        turn(("t2", "left_click", {"coordinate": [600, 300]})),
        turn(FINISH),
    )
    fast = ScriptedProvider(
        turn(("q1", "left_click", {"coordinate": [500, 500], "target": "Next"})),
        turn(("q2", "key", {"text": "Return"})),
    )
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await run(url, routed(strong, fast), sink, route_easy=True)
    assert outcome.success, outcome
    rows = sink.kinds(TraceKind.COMMAND)
    assert [c["type"] for c in rows] == ["click", "wait", "click", "click", "press", "stop"]
    assert all(r["status"] == "succeeded" for r in sink.kinds(TraceKind.RESULT))


async def test_turns_of_only_refused_calls_count_as_idle(mock_bin: Path, tmp_path: Path) -> None:
    bad = ("t1", "left_click", {"coordinate": "x"})  # announced, then refused and withdrawn
    strong = ScriptedProvider(turn(bad), turn(bad), turn(bad), turn(FINISH))
    sink = MemorySink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await run(url, routed(strong, ScriptedProvider()), sink)
    assert outcome.reason == "the model stopped acting"
    assert len(strong.requests) == 3
