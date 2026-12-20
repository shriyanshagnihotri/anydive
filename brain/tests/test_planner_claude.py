"""Tests for the Claude planner: streamed batches, early announce, results and epochs (A-5.3)."""

from __future__ import annotations

from typing import Any

import pytest
from a5_fixtures import load, replay_client
from a5_planner_helpers import ScriptedProvider, bad, call, end, frame, ok, turn

from anydive.interfaces import ModelEvent, ModelEventKind, Observation, PlannedCommand, TaskState
from anydive.planner.anthropic import AnthropicProvider
from anydive.planner.claude import ClaudePlanner, PlannerError
from anydive.planner.results import HALT_TEXT
from anydive.proto import CommandState, CommandType, ResultErrorCode

TASK = TaskState(run_id="r1", instruction="Type hello and press Return", revision=1)


async def plan_all(planner: ClaudePlanner, obs: Observation, task: TaskState = TASK) -> list[Any]:
    return [p async for p in planner.plan(obs, task)]


def ready(cmds: list[PlannedCommand]) -> list[PlannedCommand]:
    return [p for p in cmds if p.command.state is CommandState.READY]


async def test_recorded_batch_is_announced_early_and_readied_in_order() -> None:
    provider = AnthropicProvider(client=replay_client(load("provider_batch.sse")))
    planner = ClaudePlanner(provider, "claude-sonnet-5-5")
    out = await plan_all(planner, Observation(frames=[frame()]))
    states = [(p.command.state, p.rationale) for p in out]
    assert states == [
        (CommandState.ANNOUNCED, "left_click"),
        (CommandState.READY, "left_click"),
        (CommandState.ANNOUNCED, "type"),
        (CommandState.READY, "type"),
        (CommandState.ANNOUNCED, "key"),
        (CommandState.READY, "key"),
    ]
    for a, r in zip(out[::2], out[1::2], strict=True):
        assert a.command.id == r.command.id
        assert a.command.type == r.command.type
        assert a.command.based_on_frame == r.command.based_on_frame
    rd = ready(out)
    assert rd[0].command.args == {"x": 640, "y": 400, "button": "left", "count": 1}
    assert rd[1].command.args == {"text": "hello"}
    assert rd[2].command.args == {"keys": ["Enter"]}
    assert len({p.command.batch for p in out}) == 1
    (report,) = planner.reports
    assert report.cached_tokens > 0
    assert report.timing is not None and report.timing.first_tool_call_ns is not None


async def test_results_become_tool_results_on_the_next_turn() -> None:
    provider = ScriptedProvider(
        turn(("t1", "left_click", {"coordinate": [1, 2]}), ("t2", "type", {"text": "a"})),
        turn(("t3", "finish", {"outcome": "done", "reason": "ok"})),
    )
    planner = ClaudePlanner(provider, "m")
    first = ready(await plan_all(planner, Observation(frames=[frame()])))
    results = [ok(p.command.id) for p in first]
    second = ready(
        await plan_all(planner, Observation(frames=[frame("f2", "bb", alt=True)], results=results))
    )
    assert [p.command.type for p in second] == [CommandType.STOP]
    msgs = provider.requests[1].messages
    assert [m["role"] for m in msgs] == ["user", "assistant", "user"]
    blocks = msgs[2]["content"]
    assert [b.get("tool_use_id") for b in blocks[:2]] == ["t1", "t2"]
    assert all(b["toolset_name"] == "computer" and b["content"] == "OK" for b in blocks[:2])
    assert blocks[-1]["type"] == "image"
    assert second[0].command.based_on_frame is None
    assert planner.reports[1].previous_outcomes[0].ok


async def test_failed_call_halts_the_rest_of_the_turn() -> None:
    provider = ScriptedProvider(
        turn(
            ("t1", "left_click", {"coordinate": [1, 2]}),
            ("t2", "type", {"text": "a"}),
            ("t3", "key", {"text": "Return"}),
        ),
        turn(("t4", "screenshot", {})),
    )
    planner = ClaudePlanner(provider, "m")
    first = ready(await plan_all(planner, Observation(frames=[frame()])))
    cid = first[0].command.id
    await plan_all(
        planner,
        Observation(frames=[frame()], results=[bad(cid, ResultErrorCode.STALE_FRAME)]),
    )
    blocks = provider.requests[1].messages[2]["content"]
    assert blocks[0]["is_error"] is True
    assert [b["content"] for b in blocks[1:3]] == [HALT_TEXT, HALT_TEXT]


async def test_invalid_call_withdraws_its_announcement_and_stops_the_batch() -> None:
    provider = ScriptedProvider(
        [
            *call("t1", "left_click", {"coordinate": [1]}),
            *call("t2", "type", {"text": "a"}),
            end([("t1", "left_click", {"coordinate": [1]}), ("t2", "type", {"text": "a"})]),
        ],
        turn(("t3", "screenshot", {})),
    )
    planner = ClaudePlanner(provider, "m")
    out = await plan_all(planner, Observation(frames=[frame()]))
    assert [p.command.state for p in out] == [CommandState.ANNOUNCED, CommandState.WITHDRAWN]
    assert not ready(out)
    await plan_all(planner, Observation(frames=[frame()]))
    blocks = provider.requests[1].messages[2]["content"]
    assert blocks[0]["is_error"] is True and "invalid left_click" in blocks[0]["content"]
    assert blocks[1]["content"] == HALT_TEXT


async def test_cut_off_call_is_answered() -> None:
    provider = ScriptedProvider(
        [
            *call("t1", "type", {"text": "a"}),
            ModelEvent(ModelEventKind.TOOL_CALL_START, call_id="t2", tool_name="key"),
            end([("t1", "type", {"text": "a"}), ("t2", "key", {})], "max_tokens"),
        ],
        turn(("t3", "screenshot", {})),
    )
    planner = ClaudePlanner(provider, "m")
    out = await plan_all(planner, Observation(frames=[frame()]))
    # the cut-off call was announced; the loop withdraws announced commands never readied
    assert [p.command.state for p in out][-1] is CommandState.ANNOUNCED
    t1 = ready(out)[0].command.id
    await plan_all(planner, Observation(frames=[frame()], results=[ok(t1)]))
    blocks = provider.requests[1].messages[2]["content"]
    assert blocks[0]["content"] == "OK"
    assert "cut off" in blocks[1]["content"]


async def test_interrupted_turn_and_new_revision_start_a_new_epoch() -> None:
    provider = ScriptedProvider(
        turn(("t1", "type", {"text": "a"}), ("t2", "key", {"text": "Return"})),
        turn(("t3", "type", {"text": "b"})),
        turn(("t4", "type", {"text": "c"})),
    )
    planner = ClaudePlanner(provider, "m")
    gen = planner.plan(Observation(frames=[frame()]), TASK)
    await gen.__anext__()
    await gen.aclose()
    await plan_all(planner, Observation(frames=[frame()]))
    assert len(provider.requests[1].messages) == 1
    assert planner.conversation.epochs == 2
    first_text = provider.requests[1].messages[0]["content"]
    assert any("interrupted" in b.get("text", "") for b in first_text)
    new_task = TaskState(run_id="r1", instruction="Type c instead", revision=2)
    out = ready(await plan_all(planner, Observation(frames=[frame()]), new_task))
    assert out[0].command.revision == 2
    msg = provider.requests[2].messages
    assert len(msg) == 1
    assert msg[0]["content"][0]["text"] == "Task: Type c instead"
    assert "Progress so far" in str(msg[0]["content"])


async def test_turn_without_tools_is_nudged() -> None:
    provider = ScriptedProvider(
        [ModelEvent(ModelEventKind.TEXT, text="Thinking aloud"), end([], "end_turn")],
        turn(("t1", "type", {"text": "a"})),
    )
    planner = ClaudePlanner(provider, "m")
    assert await plan_all(planner, Observation(frames=[frame()])) == []
    await plan_all(planner, Observation(frames=[frame()]))
    last = provider.requests[1].messages[-1]["content"]
    assert any("called no tool" in b.get("text", "") for b in last)
    assert planner.reports[0].text == "Thinking aloud"


async def test_error_event_raises_and_next_turn_recovers() -> None:
    provider = ScriptedProvider(
        [ModelEvent(ModelEventKind.ERROR, error="overloaded")],
        turn(("t1", "type", {"text": "a"})),
    )
    planner = ClaudePlanner(provider, "m")
    with pytest.raises(PlannerError, match="overloaded"):
        await plan_all(planner, Observation(frames=[frame()]))
    out = ready(await plan_all(planner, Observation(frames=[frame()])))
    assert len(out) == 1
    assert len(provider.requests[1].messages) == 1


async def test_request_carries_toolset_and_system_prompt() -> None:
    provider = ScriptedProvider(turn(("t1", "type", {"text": "a"})))
    planner = ClaudePlanner(provider, "claude-sonnet-5-5", target="browser")
    await plan_all(planner, Observation(frames=[frame()]))
    req = provider.requests[0]
    assert req.model == "claude-sonnet-5-5"
    assert "web browser" in req.system
    assert "data" in req.system.lower()
    types = [t.get("type") for t in req.tools]
    assert "computer_toolset_20260801" in types
    names = {t.get("name") for t in req.tools}
    assert {"inspect", "launch", "finish"} <= names


async def test_announced_form_matches_ready_form_for_every_announced_call() -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("a", "left_click", {"coordinate": [1, 2]}),
        ("b", "mouse_move", {"coordinate": [3, 4]}),
        ("c", "zoom", {"region": [0, 0, 10, 10]}),
        ("d", "scroll", {"scroll_direction": "down", "text": "shift"}),
        ("e", "inspect", {"kind": "text"}),
        ("f", "wait", {"duration": 1}),
        ("g", "finish", {"outcome": "done", "reason": "x"}),
    ]
    planner = ClaudePlanner(ScriptedProvider(turn(*calls)), "m")
    out = await plan_all(planner, Observation(frames=[frame()]))
    announced = {p.command.id: p.command for p in out if p.command.state is CommandState.ANNOUNCED}
    assert {p.call_id for p in out if p.command.state is CommandState.ANNOUNCED} == {
        "a",
        "b",
        "c",
        "f",
        "g",
    }
    for p in ready(out):
        pre = announced.get(p.command.id)
        if pre is not None:
            assert (pre.type, pre.based_on_frame, pre.batch) == (
                p.command.type,
                p.command.based_on_frame,
                p.command.batch,
            )
    assert not [p for p in out if p.command.state is CommandState.WITHDRAWN]
