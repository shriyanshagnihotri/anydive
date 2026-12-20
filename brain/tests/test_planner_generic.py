"""Generic function-tool planner (A-6.2): tools, coordinate checks, batching and run_task wiring."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx2
import pytest
from a5_planner_helpers import ScriptedProvider, frame, ok, turn

from anydive.config import load_config
from anydive.interfaces import Observation, PlannedCommand, TaskState
from anydive.planner.generic import (
    BATCH_NOTE,
    GENERIC_SYSTEM_PROMPT,
    GenericPlanner,
    generic_tools,
    make_input_hook,
)
from anydive.planner.results import HALT_TEXT
from anydive.planner.select import make_planner
from anydive.proto import CommandState, CommandType
from anydive.providers import OpenRouterProvider, RetryPolicy, load_registry
from anydive.providers.openrouter import to_chat_tools

TASK = TaskState(run_id="r1", instruction="Fill the form", revision=1)
FIXTURES = Path(__file__).parent / "fixtures" / "a6"


async def plan_all(planner: GenericPlanner, obs: Observation) -> list[PlannedCommand]:
    return [p async for p in planner.plan(obs, TASK)]


def ready(cmds: list[PlannedCommand]) -> list[PlannedCommand]:
    return [p for p in cmds if p.command.state is CommandState.READY]


def test_tools_are_plain_function_tools_with_the_c2_vocabulary() -> None:
    tools = generic_tools()
    names = [t["name"] for t in tools]
    assert names[:2] == ["left_click", "double_click"]
    assert {"type", "key", "scroll", "inspect", "launch", "finish"} <= set(names)
    assert "screenshot" not in names and "zoom" not in names
    assert all("type" not in t for t in tools)  # no Anthropic toolset entries
    to_chat_tools(tools)  # every tool translates to a chat function tool


async def test_a_streamed_batch_is_announced_and_mapped_to_c2() -> None:
    provider = ScriptedProvider(
        turn(
            ("c1", "left_click", {"coordinate": [320.4, 110]}),
            ("c2", "type", {"text": "Ana Lima"}),
            ("c3", "key", {"text": "Tab"}),
        )
    )
    planner = GenericPlanner(provider, "qwen/qwen4-35b-a3b", target="browser")
    out = await plan_all(planner, Observation(frames=[frame()]))
    states = [p.command.state for p in out]
    assert states.count(CommandState.ANNOUNCED) == 3
    rd = ready(out)
    assert [p.command.type for p in rd] == [CommandType.CLICK, CommandType.TEXT, CommandType.PRESS]
    assert rd[0].command.args == {"x": 320, "y": 110, "button": "left", "count": 1}
    assert rd[0].command.based_on_frame == "f1"
    request = provider.requests[0]
    assert "pixels of the newest screenshot" in request.system
    assert "web browser" in request.system
    assert request.messages[-1]["content"][-1] == {"type": "text", "text": BATCH_NOTE}
    assert planner.reports[0].model == "openrouter:qwen/qwen4-35b-a3b"


async def test_out_of_bounds_call_halts_the_batch_and_is_explained_next_turn() -> None:
    provider = ScriptedProvider(
        turn(
            ("c1", "left_click", {"coordinate": [1500, 10]}),
            ("c2", "type", {"text": "x"}),
        ),
        turn(("c3", "finish", {"outcome": "impossible", "reason": "r"})),
    )
    planner = GenericPlanner(provider, "m")
    out = await plan_all(planner, Observation(frames=[frame()]))
    assert all(p.command.state is not CommandState.READY for p in out)
    assert [p.command.state for p in out].count(CommandState.WITHDRAWN) >= 1
    await plan_all(planner, Observation(frames=[frame("f2", "bb")]))
    results = [
        b
        for b in provider.requests[1].messages[-1]["content"]
        if isinstance(b, dict) and b.get("type") == "tool_result"
    ]
    assert "outside the 1280x800 screenshot" in results[0]["content"]
    assert results[1]["content"] == HALT_TEXT


async def test_successful_results_are_answered_ok() -> None:
    provider = ScriptedProvider(
        turn(("c1", "type", {"text": "hi"})),
        turn(("c2", "finish", {"outcome": "done", "reason": "r"})),
    )
    planner = GenericPlanner(provider, "m")
    out = await plan_all(planner, Observation(frames=[frame()]))
    cid = ready(out)[0].command.id
    await plan_all(planner, Observation(frames=[frame()], results=[ok(cid)]))
    block = provider.requests[1].messages[-1]["content"][0]
    assert block["type"] == "tool_result" and block["content"] == "OK"


def test_input_hook_converts_norm1000_and_refuses_bad_input() -> None:
    pixels = make_input_hook("pixels")
    norm = make_input_hook("norm1000")
    assert norm("left_click", {"coordinate": [500, 250]}, (1280, 800)) == {"coordinate": [640, 200]}
    assert pixels(
        "left_click_drag", {"start_coordinate": [1, 2], "coordinate": [3, 4]}, (10, 10)
    ) == {
        "start_coordinate": [1, 2],
        "coordinate": [3, 4],
    }
    assert "not valid JSON" in str(pixels("type", {"_invalid_arguments": "{"}, (10, 10)))
    assert "must be [x, y]" in str(pixels("left_click", {}, (10, 10)))
    assert "two numbers" in str(pixels("scroll", {"coordinate": ["a", 1]}, (10, 10)))
    assert pixels("type", {"text": "x"}, (10, 10)) == {"text": "x"}
    assert norm("draw_path", {"points": [[0, 0], [500, 500.4]]}, (1280, 800)) == {
        "points": [[0, 0], [640, 400]]
    }
    assert "points[1]" in str(pixels("draw_path", {"points": [[1, 1], [20, 1]]}, (10, 10)))
    assert "at least 2" in str(pixels("draw_path", {"points": [[1, 1]]}, (10, 10)))
    tool = next(t for t in generic_tools("norm1000") if t["name"] == "draw_path")
    assert "0-1000" in tool["input_schema"]["properties"]["points"]["description"]


def test_make_planner_picks_by_provider(tmp_path: Path) -> None:
    cfg = load_config({"ANYDIVE_HOME": str(tmp_path)})
    from anydive.config import ModelRef
    from anydive.planner.claude import ClaudePlanner

    claude = make_planner(ModelRef("anthropic", "claude-sonnet-5-5"), ScriptedProvider(), cfg)
    assert type(claude) is ClaudePlanner
    generic = make_planner(ModelRef("openrouter", "qwen/qwen4-35b-a3b"), ScriptedProvider(), cfg)
    assert isinstance(generic, GenericPlanner)


async def test_generic_planner_over_the_recorded_openrouter_stream() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=(FIXTURES / "openrouter_batch.sse").read_bytes())

    provider = OpenRouterProvider(
        None,
        client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        registry=load_registry(),
        retry=RetryPolicy(attempts=1),
    )
    planner = GenericPlanner(provider, "qwen/qwen4-35b-a3b")
    out: list[Any] = await plan_all(planner, Observation(frames=[frame()]))
    rd = ready(out)
    assert [p.command.type for p in rd] == [CommandType.TEXT, CommandType.CLICK]
    report = planner.reports[0]
    assert report.cost_usd is not None and report.cost_usd > 0


def test_coordinate_convention_is_stated_in_prompt_and_tools() -> None:
    norm = GenericPlanner(ScriptedProvider(), "m", target="browser", coords="norm1000")
    pix = GenericPlanner(ScriptedProvider(), "m", target="browser", coords="pixels")
    assert "0-1000 scale" in norm._system and "0-1000" not in pix._system
    click = {t["name"]: t for t in generic_tools("norm1000")}["left_click"]
    assert "0-1000" in click["input_schema"]["properties"]["coordinate"]["description"]
    drag = {t["name"]: t for t in generic_tools("norm1000")}["left_click_drag"]
    assert "0-1000" in drag["input_schema"]["properties"]["start_coordinate"]["description"]
    assert generic_tools("pixels")[0] == generic_tools()[0]
    with pytest.raises(ValueError):
        GenericPlanner(ScriptedProvider(), "m", coords="fraction")


@pytest.mark.parametrize(
    "text",
    [
        '<tool_call>{"name": "key", "arguments": {"text": "Return"}}</tool_call>',
        "ctrl+<|tool_call_end|>",
        "press the enter key",
    ],
)
async def test_a_key_name_that_is_no_key_is_refused_with_an_error(text: str) -> None:
    # A-0: a fast model put tool-call markup in a key name; the executor rejected the message
    # as bad_message and the command never got a result row. It must not be sent at all.
    provider = ScriptedProvider(
        turn(("k1", "key", {"text": text}), ("k2", "type", {"text": "x"})),
        turn(("k3", "key", {"text": "Return"})),
    )
    planner = GenericPlanner(provider, "m")
    out = await plan_all(planner, Observation(frames=[frame()]))
    assert not ready(out)  # nothing reaches the executor
    second = ready(await plan_all(planner, Observation(frames=[frame("f2", "bb")])))
    assert [p.command.args for p in second] == [{"keys": ["Enter"]}]
    results = [
        b
        for b in provider.requests[1].messages[-1]["content"]
        if isinstance(b, dict) and b.get("type") == "tool_result"
    ]
    assert "is not a key name" in results[0]["content"]
    assert results[1]["content"] == HALT_TEXT


def test_system_prompt_says_how_to_choose_from_a_dropdown() -> None:
    """Headless frames never show an open <select> list; qwen4 clicked where the list should be
    and gave up with "only Basic is offered" (G-2, form-order-pro 7/10). Typing the option's text
    into the focused dropdown works."""
    assert "type the option's visible text" in GENERIC_SYSTEM_PROMPT
    assert "do not use arrow keys" in GENERIC_SYSTEM_PROMPT
    # a left_click and type on the pre-filled quantity gave "13", not "3" (2 runs in 10)
    assert "triple_click the field" in GENERIC_SYSTEM_PROMPT
