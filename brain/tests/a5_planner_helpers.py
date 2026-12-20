"""Shared builders for the A-5 planner tests: synthetic frames, results and a scripted provider."""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from typing import Any

from a5_fixtures import solid_png

from anydive.interfaces import ModelEvent, ModelEventKind, ModelRequest
from anydive.planner.anthropic import AnthropicTurnEnd
from anydive.planner.mapping import MapContext
from anydive.proto import FrameBody, Image, ImageFormat, ResultBody, ResultErrorCode, ResultStatus

_PNG = solid_png(64, 40)
_PNG2 = solid_png(64, 40, (200, 220, 240))


def frame(frame_id: str = "f1", hash_: str = "aa", *, alt: bool = False) -> FrameBody:
    return FrameBody(
        frame_id=frame_id,
        captured_at_us=1,
        display="main",
        width=1280,
        height=800,
        hash=hash_,
        image=Image(format=ImageFormat.PNG, data=_PNG2 if alt else _PNG),
    )


def ok(cid: str) -> ResultBody:
    return ResultBody(id=cid, status=ResultStatus.SUCCEEDED, held_modifiers=[])


def bad(cid: str, code: ResultErrorCode, status: ResultStatus = ResultStatus.FAILED) -> ResultBody:
    return ResultBody(id=cid, status=status, error_code=code, held_modifiers=[])


def ctx(frame_id: str | None = "f1") -> MapContext:
    counter = itertools.count(1)
    return MapContext(
        batch="b1",
        revision=1,
        frame_id=frame_id,
        frame_size=(1280, 800),
        new_id=lambda: f"c{next(counter)}",
        cursor=(640, 400),
    )


def call(cid: str, name: str, inp: Mapping[str, Any]) -> list[ModelEvent]:
    """The two events a streamed tool call produces."""
    return [
        ModelEvent(ModelEventKind.TOOL_CALL_START, call_id=cid, tool_name=name),
        ModelEvent(ModelEventKind.TOOL_CALL, call_id=cid, tool_name=name, tool_input=dict(inp)),
    ]


def end(
    calls: Sequence[tuple[str, str, Mapping[str, Any]]], stop_reason: str = "tool_use"
) -> AnthropicTurnEnd:
    content: list[Mapping[str, Any]] = []
    for cid, name, inp in calls:
        block: dict[str, Any] = {"type": "tool_use", "id": cid, "name": name, "input": dict(inp)}
        if name not in ("inspect", "launch", "finish"):
            block["toolset_name"] = "computer"
        content.append(block)
    return AnthropicTurnEnd(
        ModelEventKind.DONE, content=tuple(content), stop_reason=stop_reason, input_tokens=10
    )


def turn(*calls: tuple[str, str, Mapping[str, Any]]) -> list[ModelEvent]:
    """A whole scripted turn: each call streamed, then DONE."""
    events: list[ModelEvent] = []
    for cid, name, inp in calls:
        events += call(cid, name, inp)
    return [*events, end(calls)]


class ScriptedProvider:
    """A ``Provider`` that replays scripted turns and records each request."""

    def __init__(self, *turns: Iterable[ModelEvent]) -> None:
        self.turns = [list(t) for t in turns]
        self.requests: list[ModelRequest] = []

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelEvent]:
        self.requests.append(request)
        events = self.turns.pop(0)

        async def gen() -> AsyncIterator[ModelEvent]:
            for event in events:
                yield event

        return gen()
