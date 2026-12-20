"""Unit tests for desktop mode: points and regions stay in the target window."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from mockbrain import desktop
from mockbrain.conn import ScenarioFailure
from mockbrain.desktop import outside, to_window

WINDOW = {"x": 100, "y": 200, "width": 300, "height": 150}
FRAME = {"frame_id": "f1", "width": 1000, "height": 800}


def cmd(ctype: str, **args: Any) -> dict[str, Any]:
    return {"id": "c1", "type": ctype, "args": args}


def test_point_moves_into_window() -> None:
    c = cmd("click", x=10, y=10)
    to_window(c, WINDOW, FRAME)
    assert c["args"] == {"x": 110, "y": 210}


def test_point_clamped_to_window() -> None:
    c = cmd("move", x=900, y=700)
    to_window(c, WINDOW, FRAME)
    assert c["args"] == {"x": 399, "y": 349}


def test_point_off_frame_kept_for_out_of_bounds() -> None:
    c = cmd("click", x=5000, y=-1)
    to_window(c, WINDOW, FRAME)
    assert c["args"] == {"x": 5000, "y": -1}


def test_drag_points_move() -> None:
    c = cmd("drag", **{"from": {"x": 0, "y": 0}, "to": {"x": 20, "y": 30}})
    to_window(c, WINDOW, FRAME)
    assert c["args"]["from"] == {"x": 100, "y": 200}
    assert c["args"]["to"] == {"x": 120, "y": 230}


def test_inspect_region_clamped_into_window() -> None:
    c = cmd("inspect", kind="image", region={"x": 0, "y": 0, "width": 1000, "height": 800})
    to_window(c, WINDOW, FRAME)
    assert c["args"]["region"] == {"x": 100, "y": 200, "width": 300, "height": 150}


def test_region_on_other_commands_untouched_and_no_args_ok() -> None:
    c = cmd("press", keys=["esc"])
    to_window(c, WINDOW, FRAME)
    assert c["args"] == {"keys": ["esc"]}
    bare: dict[str, Any] = {"id": "c2", "type": "stop"}
    to_window(bare, WINDOW, None)
    assert "args" not in bare


def frame_msg(region: dict[str, int] | None) -> dict[str, Any]:
    body: dict[str, Any] = {"frame_id": "f2"}
    if region is not None:
        body["changed_region"] = region
    return {"type": "frame", "body": body}


def test_outside_menu_bar_clock() -> None:
    assert outside(frame_msg({"x": 900, "y": 2, "width": 23, "height": 13}), WINDOW)


def test_change_in_window_counts() -> None:
    assert not outside(frame_msg({"x": 390, "y": 340, "width": 50, "height": 50}), WINDOW)


def test_full_frame_change_counts() -> None:
    assert not outside(frame_msg(None), WINDOW)


class FakeConn:
    result: ClassVar[dict[str, Any]] = {}

    def __init__(self, url: str, name: str) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def open(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def send(self, mtype: str, body: dict[str, Any]) -> None:
        self.sent.append((mtype, body))

    async def next(self, match: Any, within: float, what: str) -> dict[str, Any]:
        if what == "launch result":
            return {"type": "result", "body": FakeConn.result}
        return {"type": what.split()[-1]}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[FakeConn]:
    monkeypatch.setattr(desktop, "Connection", FakeConn)

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(desktop.asyncio, "sleep", no_sleep)
    return FakeConn


async def test_probe_window_reads_bounds(fake: type[FakeConn]) -> None:
    fake.result = {
        "status": "succeeded",
        "window": {"app": "TextEdit", "bounds": {"x": 1, "y": 2, "width": 30, "height": 40}},
    }
    assert await desktop.probe_window("ws://x", "TextEdit", {}) == {
        "x": 1,
        "y": 2,
        "width": 30,
        "height": 40,
    }


@pytest.mark.parametrize(
    "result",
    [
        {"status": "failed", "error": {"code": "not_allowed"}},
        {"status": "succeeded", "window": {"app": "TextEdit"}},
        {"status": "succeeded", "window": {"bounds": {"x": 0, "y": 0, "width": 1, "height": 9}}},
    ],
)
async def test_probe_window_fails_without_usable_window(
    fake: type[FakeConn], result: dict[str, Any]
) -> None:
    fake.result = result
    with pytest.raises(ScenarioFailure):
        await desktop.probe_window("ws://x", "TextEdit", {})
