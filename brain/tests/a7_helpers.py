"""Shared helpers for A-7 safety tests: commands, readback trees and a fake session."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from anydive.interfaces import GateContext, PlannedCommand
from anydive.proto import (
    Command,
    CommandState,
    CommandType,
    FrameBody,
    InspectArgs,
    InspectKind,
    ReadbackBody,
    ResultBody,
)

_N = iter(range(1, 1_000_000))


def cmd(ctype: str, **args: Any) -> Command:
    """A ready C-2 command."""
    i = f"c{next(_N)}"
    return Command(
        id=i,
        batch=i,
        revision=1,
        state=CommandState.READY,
        type=CommandType(ctype),
        args=args or None,
    )


def planned(ctype: str, **args: Any) -> PlannedCommand:
    """A planned command, as the loop hands it to the gate."""
    return PlannedCommand(cmd(ctype, **args))


def node(
    role: str,
    name: str = "",
    box: tuple[int, int, int, int] | None = None,
    *children: Mapping[str, Any],
    states: Sequence[str] = (),
    **attributes: str,
) -> dict[str, Any]:
    """A readback node as the browser's dom kind sends it."""
    n: dict[str, Any] = {"role": role}
    if name:
        n["name"] = name
    if box is not None:
        n["bounds"] = {"x": box[0], "y": box[1], "width": box[2], "height": box[3]}
    if states:
        n["states"] = list(states)
    if attributes:
        n["attributes"] = dict(attributes)
    if children:
        n["children"] = list(children)
    return n


class FakeSession:
    """A C-6 ``ExecutorSession`` that answers every inspect with one fixed tree."""

    def __init__(
        self,
        nodes: Sequence[Mapping[str, Any]],
        url: str = "http://127.0.0.1:8000/page.html",
        *,
        fail: bool = False,
        kinds: Sequence[InspectKind] | None = None,
    ) -> None:
        self.nodes, self.url, self.fail = list(nodes), url, fail
        self.inspects: list[InspectArgs] = []
        self.ran: list[Command] = []
        if kinds is not None:
            caps = type("Caps", (), {"inspect_kinds": list(kinds)})()
            self.hello = type("Hello", (), {"capabilities": caps})()

    def latest_frame(self) -> FrameBody | None:
        return None

    async def run(self, command: Command) -> ResultBody:  # pragma: no cover - gates never run
        self.ran.append(command)
        raise AssertionError("a gate must never run a command")

    async def inspect(self, args: InspectArgs, based_on_frame: str | None = None) -> ReadbackBody:
        self.inspects.append(args)
        if self.fail:
            raise RuntimeError("inspect failed")
        return ReadbackBody(
            id=f"i{len(self.inspects)}",
            kind=args.kind,
            payload={"nodes": self.nodes},
            truncated=False,
            url=self.url or None,
        )


def ctx(session: FakeSession | None = None, mode: str = "interactive") -> GateContext:
    """A gate context with an optional session."""
    return GateContext("run1", mode, None, (), session=session, instruction="do the task")
