"""Claude planner with ``plan_steps``: Claude names the steps, a fast executor runs them (A-6.8).

:class:`StepPlanner` is the Claude planner plus one custom tool, ``plan_steps``
(:data:`anydive.chain.PLAN_STEPS_TOOL`). A ``plan_steps`` call maps to no command: the loop
takes the steps after the turn (:meth:`StepPlanner.take_steps`), runs them with the chain runner
and hands back the report (:meth:`StepPlanner.chain_done`), which becomes that call's tool
result on Claude's next turn, next to the new screenshot.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from anydive.chain import PLAN_STEPS_TOOL, STEPS_PROMPT, ChainReport, Step, parse_steps
from anydive.interfaces import Observation, Provider, TaskState
from anydive.planner.claude import ClaudePlanner
from anydive.planner.mapping import CallPlan, MapContext
from anydive.planner.results import CallOutcome
from anydive.planner.tools import planner_tools, system_prompt
from anydive.proto import Command

__all__ = ["StepPlanner"]


class StepPlanner(ClaudePlanner):
    """A :class:`ClaudePlanner` that may hand named steps to the fast executor."""

    def __init__(
        self,
        provider: Provider,
        model: str,
        *,
        target: str = "macos",
        checked: bool = False,
        keep_frames: int = 3,
        system: str | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
        **kw: Any,
    ) -> None:
        super().__init__(
            provider,
            model,
            target=target,
            keep_frames=keep_frames,
            system=system
            if system is not None
            else system_prompt(target, checked=checked) + STEPS_PROMPT,
            tools=list(tools) if tools is not None else [*planner_tools(), PLAN_STEPS_TOOL],
            **kw,
        )
        self._steps: tuple[str, list[Step]] | None = None
        self._chain_text: dict[str, tuple[str, bool]] = {}
        #: Steps per plan_steps call, for diagnostics.
        self.planned: list[int] = []

    def take_steps(self) -> list[Step]:
        """The steps of this turn's ``plan_steps`` call, once; empty when there was none."""
        if self._steps is None:
            return []
        _, steps = self._steps
        return steps

    def chain_done(self, report: ChainReport) -> None:
        """The chain's report: the tool result of the ``plan_steps`` call."""
        if self._steps is None:
            return
        call_id, _ = self._steps
        self._chain_text[call_id] = (report.text(), report.ok)
        self._steps = None

    def interrupt(self, note: str = "") -> None:
        self._steps = None
        super().interrupt(note)

    def _map(
        self,
        call_id: str,
        name: str,
        tool_input: Mapping[str, Any],
        ctx: MapContext,
        toolset: str | None,
        pre: Command | None,
    ) -> CallPlan:
        if name != PLAN_STEPS_TOOL["name"]:
            return super()._map(call_id, name, tool_input, ctx, toolset, pre)
        steps = parse_steps(tool_input)
        if isinstance(steps, str):
            return CallPlan(call_id, name, None, error=f"invalid plan_steps call: {steps}")
        if self._steps is not None:
            return CallPlan(call_id, name, None, error="call plan_steps once per response")
        self._steps = (call_id, steps)
        self.planned.append(len(steps))
        return CallPlan(call_id, name, None, local="steps", summary=f"plan_steps ({len(steps)})")

    def _prepare(self, obs: Observation, task: TaskState) -> tuple[bool, tuple[CallOutcome, ...]]:
        if self._chain_text or any(p.local == "steps" for p in self._pending):
            self._pending = [self._with_report(p) for p in self._pending]
            self._chain_text = {}
        self._steps = None
        return super()._prepare(obs, task)

    def _with_report(self, plan: CallPlan) -> CallPlan:
        if plan.local != "steps":
            return plan
        text, ok = self._chain_text.get(plan.call_id, ("The steps were not run.", False))
        return replace(plan, extra={"text": text, "ok": ok})
