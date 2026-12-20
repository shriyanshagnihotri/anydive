"""Tests for the context manager: epochs, frame dedupe and the running summary (A-5.5)."""

from __future__ import annotations

from a5_planner_helpers import ctx, frame

from anydive.planner.context import Conversation, Summary
from anydive.planner.mapping import map_call
from anydive.planner.results import CallOutcome


def images(msg: object) -> int:
    assert isinstance(msg, dict)
    return sum(1 for b in msg["content"] if b.get("type") == "image")


def test_epoch_keeps_last_distinct_frames() -> None:
    conv = Conversation(keep_frames=2)
    frames = [frame("f1", "a"), frame("f2", "a"), frame("f3", "b"), frame("f4", "c", alt=True)]
    conv.start_epoch("Do it", "Turn 1: ok", frames, "note")
    (msg,) = conv.messages
    texts = [b["text"] for b in msg["content"] if b["type"] == "text"]
    assert texts[0] == "Task: Do it"
    assert "Progress so far:\nTurn 1: ok" in texts
    assert "Current screen (frame f4):" in texts
    assert "Earlier screen (frame f3):" in texts
    assert images(msg) == 2
    assert conv.shown_frame is not None and conv.shown_frame.frame_id == "f4"


def test_add_user_appends_new_frame_only_when_changed() -> None:
    conv = Conversation()
    conv.start_epoch("x", "", [frame("f1", "a")])
    conv.add_assistant([{"type": "text", "text": "hi"}])
    conv.add_user([], frame("f1", "a"), "go on")
    assert images(conv.messages[-1]) == 0
    assert "has not changed" in conv.messages[-1]["content"][-1]["text"]
    conv.add_user([], frame("f2", "b", alt=True))
    assert images(conv.messages[-1]) == 1
    assert conv.images == 2


def test_summary_is_bounded() -> None:
    s = Summary()
    plan = map_call("t", "type", {"text": "a"}, ctx(), toolset="computer")
    for i in range(50):
        s.add_turn(i, [CallOutcome(plan, True, False, "ok")])
    assert len(s.lines) == 40
    assert s.text().startswith("(10 earlier turns omitted)")
    assert "type 1 chars -> ok" in s.text()
