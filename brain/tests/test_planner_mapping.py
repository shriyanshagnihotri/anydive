"""Tests for mapping computer toolset calls to C-2 commands (A-5.3)."""

from __future__ import annotations

import pytest
from a5_planner_helpers import ctx

from anydive.planner.mapping import (
    COMPUTER_TOOLSET,
    first_command_type,
    map_call,
    to_w3c_key,
    to_w3c_keys,
)
from anydive.proto import CommandState, CommandType


@pytest.mark.parametrize(
    ("name", "expected"),
    [("Return", "Enter"), ("super", "cmd"), ("Up", "ArrowUp"), ("space", " "), ("F5", "F5")],
)
def test_xdotool_names_map_to_w3c(name: str, expected: str) -> None:
    assert to_w3c_key(name) == expected


def test_combo_lowercases_letters_with_modifiers() -> None:
    assert to_w3c_keys("ctrl+S") == ["ctrl", "s"]
    assert to_w3c_keys("cmd+shift+t") == ["cmd", "shift", "t"]


def test_click_uses_frame_and_reuses_announced_id() -> None:
    plan = map_call(
        "t1",
        "double_click",
        {"coordinate": [10, 20], "text": "shift"},
        ctx(),
        toolset=COMPUTER_TOOLSET,
        first_id="pre",
    )
    (cmd,) = plan.commands
    assert cmd.id == "pre"
    assert cmd.type is CommandType.CLICK
    assert cmd.state is CommandState.READY
    assert cmd.based_on_frame == "f1"
    assert cmd.args == {"x": 10, "y": 20, "button": "left", "count": 2, "modifiers": ["shift"]}


def test_click_without_coordinate_uses_cursor_and_moves_it() -> None:
    c = ctx()
    map_call("t1", "mouse_move", {"coordinate": [5, 6]}, c, toolset=COMPUTER_TOOLSET)
    plan = map_call("t2", "left_click", {}, c, toolset=COMPUTER_TOOLSET)
    assert plan.commands[0].args is not None
    assert (plan.commands[0].args["x"], plan.commands[0].args["y"]) == (5, 6)


def test_scroll_with_modifier_is_wrapped_in_hold_and_release() -> None:
    plan = map_call(
        "t1",
        "scroll",
        {"coordinate": [1, 2], "scroll_direction": "down", "scroll_amount": 2, "text": "ctrl"},
        ctx(),
        toolset=COMPUTER_TOOLSET,
    )
    assert [c.type for c in plan.commands] == [
        CommandType.HOLD,
        CommandType.SCROLL,
        CommandType.RELEASE,
    ]
    assert plan.commands[1].args == {"x": 1, "y": 2, "dx": 0, "dy": 200}
    assert plan.commands[0].based_on_frame is None


def test_key_repeat_and_type_and_wait_split() -> None:
    keys = map_call("t1", "key", {"text": "Return", "repeat": 3}, ctx(), toolset=COMPUTER_TOOLSET)
    assert [c.args for c in keys.commands] == [{"keys": ["Enter"]}] * 3
    assert len({c.id for c in keys.commands}) == 3
    typed = map_call("t2", "type", {"text": "hi"}, ctx(), toolset=COMPUTER_TOOLSET)
    assert typed.commands[0].args == {"text": "hi"}
    wait = map_call("t3", "wait", {"duration": 25}, ctx(), toolset=COMPUTER_TOOLSET)
    assert [c.args for c in wait.commands] == [{"ms": 10000}, {"ms": 10000}, {"ms": 5000}]


def test_zoom_is_a_still_inspect_of_a_clamped_region() -> None:
    plan = map_call("t1", "zoom", {"region": [1200, 700, 1400, 900]}, ctx(), toolset="computer")
    (cmd,) = plan.commands
    assert cmd.type is CommandType.INSPECT
    region = {"x": 1200, "y": 700, "width": 80, "height": 100}
    assert cmd.args == {"kind": "still", "region": region}
    assert cmd.based_on_frame == "f1"


def test_custom_tools() -> None:
    insp = map_call(
        "t1",
        "inspect",
        {"kind": "accessibility", "query": {"role": "button", "x": "y"}},
        ctx(),
        toolset=None,
    )
    assert insp.commands[0].args == {"kind": "accessibility", "query": {"role": "button"}}
    assert insp.commands[0].based_on_frame is None
    fin = map_call("t2", "finish", {"outcome": "done", "reason": "saved"}, ctx(), toolset=None)
    assert fin.commands[0].type is CommandType.STOP
    assert fin.commands[0].args == {"outcome": "done", "reason": "saved"}
    launch = map_call("t3", "launch", {"url": "https://example.test"}, ctx(), toolset=None)
    assert launch.commands[0].args == {"url": "https://example.test"}


def test_local_calls_have_no_commands() -> None:
    plan = map_call("t1", "screenshot", {}, ctx(), toolset=COMPUTER_TOOLSET)
    assert plan.local == "screenshot"
    assert plan.commands == ()


@pytest.mark.parametrize(
    ("name", "inp"),
    [
        ("left_click", {"coordinate": [1]}),
        ("scroll", {"scroll_direction": "sideways"}),
        ("key", {"text": "a", "repeat": 0}),
        ("left_mouse_down", {}),
        ("finish", {"outcome": "maybe"}),
        ("launch", {"app": "A", "url": "B"}),
        ("left_click", {"coordinate": [1, 2], "text": "q"}),
    ],
)
def test_invalid_input_gives_an_error_plan(name: str, inp: dict[str, object]) -> None:
    plan = map_call("t1", name, inp, ctx(), toolset=COMPUTER_TOOLSET)
    assert plan.error
    assert plan.commands == ()


def test_announce_types() -> None:
    assert first_command_type("left_click") is CommandType.CLICK
    assert first_command_type("type") is CommandType.TEXT
    assert first_command_type("screenshot") is None


def test_draw_path_maps_to_one_drag_with_path() -> None:
    c = ctx()
    plan = map_call(
        "t1",
        "draw_path",
        {
            "points": [[10, 50], [20, 40], [30.4, 45], [40, 50]],
            "duration_ms": 900,
            "easing": "ease_in_out",
        },
        c,
        toolset=None,
    )
    (cmd,) = plan.commands
    assert cmd.type is CommandType.DRAG
    assert cmd.based_on_frame == "f1"
    assert cmd.args == {
        "from": {"x": 10, "y": 50},
        "to": {"x": 40, "y": 50},
        "path": [{"x": 20, "y": 40}, {"x": 30, "y": 45}],
        "duration_ms": 900,
        "easing": "ease_in_out",
    }
    assert c.cursor == (40, 50)
    two = map_call("t2", "draw_path", {"points": [[1, 2], [3, 4]]}, c, toolset=None)
    assert two.commands[0].args == {"from": {"x": 1, "y": 2}, "to": {"x": 3, "y": 4}}


@pytest.mark.parametrize(
    "inp",
    [
        {"points": [[1, 2]]},
        {"points": [[1, 2], [3]]},
        {"points": "1,2 3,4"},
        {"points": [[1, 2], [3, 4]], "easing": "bounce"},
        {"points": [[i, i] for i in range(503)]},
    ],
)
def test_draw_path_refuses_bad_input(inp: dict[str, object]) -> None:
    plan = map_call("t1", "draw_path", inp, ctx(), toolset=None)
    assert plan.error is not None
    assert not plan.commands


def test_key_names_are_checked_against_the_c1_keys() -> None:
    from anydive.planner.mapping import key_error, to_w3c_keys

    for good in ("Return", "cmd+shift+z", "ctrl+a", "F5", "space", "Page_Down", "a", "+", "Esc"):
        assert key_error(to_w3c_keys(good)) is None, good
    for bad in ("<tool_call>", "F25", "press enter", "x" * 40, "Num_Lock"):
        assert key_error(to_w3c_keys(bad)), bad
