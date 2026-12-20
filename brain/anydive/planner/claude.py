"""Claude planner: the C-6 ``Planner`` default (A-5.3).

Each :meth:`ClaudePlanner.plan` call is one model turn. It first answers the previous turn's
tool calls from the observation (results, readbacks, newest frame), then streams the next call
and yields C-2 commands as the tool calls stream in:

1. when a ``tool_use`` block opens and its first command type is known from the name, an
   ``announced`` command reserves its place in the executor queue (DR-1, "announce early");
2. when the block closes with complete input, the call is mapped (:mod:`.mapping`) and its
   commands are yielded ``ready``, the first one reusing the announced id;
3. a call that cannot be mapped stops the batch: its announced command is yielded
   ``withdrawn`` and no later call of the turn produces commands (they are answered with the
   documented halt text next turn).

The planner keeps no state the loop has to manage beyond calling ``plan`` again with the next
observation. If the consumer stops iterating early (a new instruction, a takeover), the partial
turn is discarded and the next turn starts a new epoch (:mod:`.context`).
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final

from anydive.interfaces import (
    ModelEventKind,
    ModelRequest,
    Observation,
    PlannedCommand,
    Provider,
    TaskState,
)
from anydive.planner.anthropic import AnthropicTurnEnd, CallTiming
from anydive.planner.context import Conversation, Summary
from anydive.planner.mapping import (
    COMPUTER_TOOLSET,
    LOCAL_CALLS,
    CallPlan,
    MapContext,
    announces_frame,
    first_command_type,
    map_call,
)
from anydive.planner.results import CallOutcome, render_results
from anydive.planner.tools import CUSTOM_TOOLS, HAND_OFF_TOOL, planner_tools, system_prompt
from anydive.proto import Command, CommandState, CommandType, FrameBody

__all__ = ["ClaudePlanner", "InputHook", "PlannerError", "PlannerRefusal", "TurnReport"]

#: ``(tool name, input, frame size) -> input to map, or an error text for the model``.
InputHook = Callable[[str, Mapping[str, Any], tuple[int, int]], Mapping[str, Any] | str]

_CUSTOM_NAMES: Final = frozenset(str(t["name"]) for t in CUSTOM_TOOLS)
_CALL_EVENTS: Final = frozenset({ModelEventKind.TOOL_CALL_START, ModelEventKind.TOOL_CALL})
_NO_SCREEN_CHANGE: Final = frozenset({CommandType.INSPECT, CommandType.WAIT, CommandType.STOP})
_NO_TOOL_NOTE: Final = "You called no tool. Continue the task with the tools, or call finish."
_HAND_OFF: Final = str(HAND_OFF_TOOL["name"])
#: Longest hand-off task shown on the card.
_HAND_OFF_MAX: Final = 200


class PlannerError(Exception):
    """The model call failed. The message never contains a key."""


class PlannerRefusal(PlannerError):
    """The model declined the request (``stop_reason: refusal``)."""


@dataclass(frozen=True, slots=True)
class TurnReport:
    """What one planner turn did, for the loop's metrics and trace."""

    turn: int
    batch: str
    model: str
    calls: tuple[CallPlan, ...] = ()
    text: str = ""
    stop_reason: str | None = None
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    timing: CallTiming | None = None
    new_epoch: bool = False
    previous_outcomes: tuple[CallOutcome, ...] = field(default=())


class ClaudePlanner:
    """Plans batches of C-2 commands with Claude and the computer use toolset.

    ``model`` may be changed between turns (the loop sets it from the ``Router``).
    """

    def __init__(
        self,
        provider: Provider,
        model: str,
        *,
        target: str = "macos",
        keep_frames: int = 3,
        max_images: int = 12,
        max_tokens: int = 4096,
        metadata: Mapping[str, str] | None = None,
        id_prefix: str = "a",
        system: str | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        prepare_input: InputHook | None = None,
        provider_name: str | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.summary = Summary()
        self.reports: list[TurnReport] = []
        self._system = system if system is not None else system_prompt(target)
        self._tools = list(tools) if tools is not None else planner_tools()
        # Hooks for planners that reuse this one with plain function tools (A-6.2): check and
        # normalise each call's input before mapping, and name the provider in reports.
        self._prepare_input = prepare_input
        self._provider_name = provider_name
        self._max_tokens = max_tokens
        self._metadata = dict(metadata or {})
        self._conv = Conversation(keep_frames=keep_frames, max_images=max_images)
        self._pending: list[CallPlan] = []
        self._cut_off: frozenset[str] = frozenset()
        self._answered = True
        self._interrupted = False
        self._revision: int | None = None
        self._cursor: tuple[int, int] | None = None
        self._turn = 0
        self._prefix = id_prefix
        self._ids = itertools.count(1)
        #: This turn's ``hand_off`` call (call id, task) until the loop takes it (RFC 0005).
        self._handoff: tuple[str, str] | None = None
        self._handoff_call: str | None = None
        self._handoff_text: dict[str, tuple[str, bool]] = {}

    @property
    def conversation(self) -> Conversation:
        """The current epoch (read-only use: tests and diagnostics)."""
        return self._conv

    def interrupt(self, note: str = "") -> None:
        """Drop the pending turn: the next turn starts a new epoch from the summary and frames.

        The loop calls this after a disconnect or takeover, when the pending calls' results are
        lost or meaningless.
        """
        self._interrupted = True
        self._handoff = None
        if note:
            self.summary.add(note)

    def take_handoff(self) -> str | None:
        """What this turn's ``hand_off`` call asks the person to do, once; None when there was
        none. The loop hands off and reports back with :meth:`handoff_done`."""
        if self._handoff is None:
            return None
        self._handoff_call, task = self._handoff
        self._handoff = None
        return task

    def handoff_done(self, continued: bool, by: str) -> None:
        """The person's answer to the taken hand-off: the tool result of that call."""
        if self._handoff_call is None:
            return
        text = (
            f"The person finished and pressed continue ({by}). Look at the new screenshot "
            "before acting; do not repeat the step they did."
            if continued
            else f"The person did not continue ({by})."
        )
        self._handoff_text[self._handoff_call] = (text, continued)
        self._handoff_call = None

    def _new_id(self) -> str:
        return f"{self._prefix}{next(self._ids):05d}"

    # --- turn preparation ---------------------------------------------------------------------

    def _with_handoff(self, plan: CallPlan) -> CallPlan:
        if plan.local != "handoff":
            return plan
        text, ok = self._handoff_text.get(plan.call_id, ("The hand-off did not happen.", False))
        return replace(plan, extra={"text": text, "ok": ok})

    def _prepare(self, obs: Observation, task: TaskState) -> tuple[bool, tuple[CallOutcome, ...]]:
        if self._handoff_text or any(p.local == "handoff" for p in self._pending):
            self._pending = [self._with_handoff(p) for p in self._pending]
            self._handoff_text = {}
        self._handoff = None
        latest = obs.frames[-1] if obs.frames else None
        if self._cursor is None and latest is not None:
            self._cursor = (latest.width // 2, latest.height // 2)
        outcomes: tuple[CallOutcome, ...] = ()
        blocks: list[dict[str, object]] = []
        if self._pending and not self._interrupted:
            rendered, done = render_results(
                self._pending,
                {r.id: r for r in obs.results},
                {r.id: r for r in obs.readbacks},
                latest,
                self._cursor or (0, 0),
                self._cut_off,
            )
            blocks, outcomes = rendered, tuple(done)
            self.summary.add_turn(self._turn - 1, outcomes)
        elif not self._answered and not self._interrupted:
            self.summary.add_turn(self._turn - 1, ())
        notes = [obs.summary] if obs.summary else []
        revised = self._revision is not None and task.revision != self._revision
        if revised:
            notes.append("The user gave a new instruction; it replaces the earlier task.")
        if self._interrupted:
            notes.append("Your previous turn was interrupted before it finished.")
        new_images = sum(1 for b in blocks if isinstance(b.get("content"), list)) + 1
        if (
            self._conv.empty
            or revised
            or self._interrupted
            or self._conv.images + new_images > self._conv.max_images
        ):
            self._conv.start_epoch(
                task.instruction, self.summary.text(), obs.frames, " ".join(notes)
            )
            new_epoch = True
        else:
            text = " ".join([*notes, "" if self._pending else _NO_TOOL_NOTE]).strip()
            self._conv.add_user(blocks, latest, text)
            new_epoch = False
        self._pending, self._cut_off = [], frozenset()
        self._interrupted, self._answered = False, True
        self._revision = task.revision
        return new_epoch, outcomes

    # --- planning -----------------------------------------------------------------------------

    async def plan(self, obs: Observation, task: TaskState) -> AsyncGenerator[PlannedCommand]:
        """Run one model turn and yield its commands as they stream (C-6 ``Planner``)."""
        self._turn += 1
        new_epoch, previous = self._prepare(obs, task)
        shown = self._conv.shown_frame
        ctx = MapContext(
            batch=f"{self._prefix}b{self._turn:04d}",
            revision=task.revision,
            frame_id=shown.frame_id if shown else None,
            frame_size=(shown.width, shown.height) if shown else (0, 0),
            new_id=self._new_id,
            cursor=self._cursor or (0, 0),
        )
        request = ModelRequest(
            role="planner",
            model=self.model,
            system=self._system,
            messages=list(self._conv.messages),
            tools=self._tools,
            max_tokens=self._max_tokens,
            metadata=self._metadata,
        )
        announced: dict[str, Command] = {}
        plans: list[CallPlan] = []
        # A wait is held back until a call that runs on the executor follows it (a screenshot
        # does not count): a wait that ends a turn which
        # already changed the screen runs with 0 ms, since the loop sends a screenshot taken
        # once the screen has reacted anyway (A-6.7).
        held: list[PlannedCommand] = []
        acted = False
        halted, finished = False, False
        text: list[str] = []
        end: AnthropicTurnEnd | None = None
        self._answered = False
        try:
            async for event in await self.provider.stream(request):
                if held and event.kind in _CALL_EVENTS and event.tool_name not in LOCAL_CALLS:
                    for planned in held:
                        yield planned
                    held = []
                if event.kind is ModelEventKind.TOOL_CALL_START and not halted:
                    cmd = self._announce(event.call_id, event.tool_name, ctx, shown)
                    if cmd is not None and event.call_id:
                        announced[event.call_id] = cmd
                        yield PlannedCommand(cmd, event.call_id, event.tool_name or "")
                elif event.kind is ModelEventKind.TOOL_CALL and event.call_id:
                    name = event.tool_name or ""
                    toolset = None if name in _CUSTOM_NAMES else COMPUTER_TOOLSET
                    pre = announced.pop(event.call_id, None)
                    if halted:
                        plans.append(CallPlan(event.call_id, name, toolset, summary=name))
                        if pre is not None:
                            yield _withdrawn(pre, event.call_id)
                        continue
                    plan = self._map(event.call_id, name, event.tool_input or {}, ctx, toolset, pre)
                    if pre is not None and plan.commands and not _matches(pre, plan.commands[0]):
                        plan = CallPlan(
                            event.call_id, name, toolset, error="internal: announce mismatch"
                        )
                    plans.append(plan)
                    if plan.error or (pre is not None and not plan.commands):
                        halted = halted or plan.error is not None
                        if pre is not None:
                            yield _withdrawn(pre, event.call_id)
                    ready = [
                        PlannedCommand(command, event.call_id, name, note="".join(text))
                        for command in plan.commands
                    ]
                    if name == "wait" and ready and not plan.error:
                        held = ready
                        continue
                    acted = acted or any(c.type not in _NO_SCREEN_CHANGE for c in plan.commands)
                    for planned in ready:
                        yield planned
                elif event.kind is ModelEventKind.TEXT:
                    text.append(event.text)
                elif event.kind is ModelEventKind.ERROR:
                    raise PlannerError(event.error or "model call failed")
                elif isinstance(event, AnthropicTurnEnd):
                    end = event
            for planned in held:  # a trailing wait after an action is run with 0 ms
                yield _no_wait(planned) if acted else planned
            finished = True
        finally:
            if not finished:
                self._interrupted = True
                self.summary.add(f"Turn {self._turn}: interrupted.")
        self._cursor = ctx.cursor
        if end is None:
            raise PlannerError("the model stream ended without a final message")
        self._finish_turn(end, plans, ctx, "".join(text), new_epoch, previous)

    def _map(
        self,
        call_id: str,
        name: str,
        tool_input: Mapping[str, Any],
        ctx: MapContext,
        toolset: str | None,
        pre: Command | None,
    ) -> CallPlan:
        if name == _HAND_OFF:
            return self._map_handoff(call_id, tool_input)
        if self._prepare_input is not None:
            prepared = self._prepare_input(name, tool_input, ctx.frame_size)
            if isinstance(prepared, str):
                return CallPlan(call_id, name, toolset, error=prepared)
            tool_input = prepared
        return map_call(
            call_id, name, tool_input, ctx, toolset=toolset, first_id=pre.id if pre else None
        )

    def _map_handoff(self, call_id: str, tool_input: Mapping[str, Any]) -> CallPlan:
        task = " ".join(str(tool_input.get("task", "")).split())[:_HAND_OFF_MAX]
        if not task:
            return CallPlan(call_id, _HAND_OFF, None, error="invalid hand_off call: give a task")
        if self._handoff is not None:
            return CallPlan(call_id, _HAND_OFF, None, error="call hand_off once per response")
        self._handoff = (call_id, task)
        return CallPlan(call_id, _HAND_OFF, None, local="handoff", summary="hand_off")

    def _announce(
        self, call_id: str | None, name: str | None, ctx: MapContext, shown: FrameBody | None
    ) -> Command | None:
        ctype = first_command_type(name or "")
        if ctype is None or not call_id:
            return None
        return Command(
            id=self._new_id(),
            batch=ctx.batch,
            revision=ctx.revision,
            based_on_frame=shown.frame_id if shown and announces_frame(name or "") else None,
            state=CommandState.ANNOUNCED,
            type=ctype,
        )

    def _finish_turn(
        self,
        end: AnthropicTurnEnd,
        plans: Sequence[CallPlan],
        ctx: MapContext,
        text: str,
        new_epoch: bool,
        previous: tuple[CallOutcome, ...],
    ) -> None:
        self._conv.add_assistant(end.content)
        by_id = {p.call_id: p for p in plans}
        ordered: list[CallPlan] = []
        cut: set[str] = set()
        for block in end.content:
            if block.get("type") != "tool_use":
                continue
            bid, name = str(block.get("id")), str(block.get("name"))
            toolset = str(block["toolset_name"]) if block.get("toolset_name") else None
            plan = by_id.get(bid)
            if plan is None:
                plan = CallPlan(bid, name, toolset, summary=name)
                cut.add(bid)
            elif plan.toolset != toolset:
                # the API says which toolset the call belongs to; the result must echo that
                plan = replace(plan, toolset=toolset)
            ordered.append(plan)
        self._pending, self._cut_off = ordered, frozenset(cut)
        self.reports.append(
            TurnReport(
                turn=self._turn,
                batch=ctx.batch,
                model=f"{self._provider_name}:{self.model}" if self._provider_name else self.model,
                calls=tuple(ordered),
                text=text,
                stop_reason=end.stop_reason,
                input_tokens=end.input_tokens,
                cached_tokens=end.cached_tokens,
                output_tokens=end.output_tokens,
                cost_usd=end.cost_usd,
                timing=end.timing,
                new_epoch=new_epoch,
                previous_outcomes=previous,
            )
        )
        if end.stop_reason == "refusal":
            self._interrupted = True
            raise PlannerRefusal("the model declined this request")


def _matches(announced: Command, ready: Command) -> bool:
    """An announced command and its ready form must agree on everything but state and args."""
    keys = ("id", "batch", "revision", "based_on_frame", "type", "deadline_ms")
    return all(getattr(announced, k) == getattr(ready, k) for k in keys)


def _no_wait(planned: PlannedCommand) -> PlannedCommand:
    command = planned.command
    args = {**(command.args or {}), "ms": 0}
    return replace(planned, command=command.model_copy(update={"args": args}))


def _withdrawn(command: Command, call_id: str) -> PlannedCommand:
    return PlannedCommand(
        command.model_copy(update={"state": CommandState.WITHDRAWN}), call_id, "withdrawn"
    )
