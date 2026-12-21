"""Run a list of named steps: ground, act, check, next; stop at the first doubt (A-6.8).

For each step the runner

1. **grounds** the named control from a DOM readback (accessibility on macOS) filtered by its
   label (:mod:`.ground`). A ``type`` without a target types into the focused element. A
   control that is off screen is scrolled into view first. When the readback has no such
   control, a fast model (:class:`ModelGrounder`, e.g. qwen4-35b-a3b) may point at it on the
   newest frame; a readback of the hit target must then show the label, else the chain stops;
2. **acts** with exactly the commands the step needs (a click; a click and typing; a key);
3. **checks** the step's ``expect`` (or, for typing, the field's value) by readback, polling
   until it holds or :attr:`ChainTimings.check_s` runs out. No model is asked.

Any doubt stops the chain: not found, ambiguous, an action that did not succeed, a hit target
that does not carry the label, or a check that does not hold. The report goes back to Claude,
which alone decides what comes next and whether the task is done.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from anydive.chain.ground import Candidate, Pick, hit_names, label_matches, pick
from anydive.chain.steps import Expect, Step
from anydive.planner.mapping import to_w3c_keys
from anydive.proto import (
    CommandType,
    FrameBody,
    InspectArgs,
    InspectKind,
    InspectQuery,
    ReadbackBody,
    Region,
    ResultBody,
    ResultStatus,
)

__all__ = [
    "Actuator",
    "ChainReport",
    "ChainRunner",
    "ChainTimings",
    "Locator",
    "StepOutcome",
]

log = logging.getLogger(__name__)

#: Reasons a chain stops early (reported to Claude and in the chain log).
REASONS: Final = (
    "not_found",
    "ambiguous",
    "offscreen",
    "hit_mismatch",
    "action_failed",
    "expect_failed",
    "readback_failed",
)
_HIT_BOX: Final = 3


class Actuator(Protocol):
    """What the runner needs from the loop."""

    def latest_frame(self) -> FrameBody | None: ...

    #: Frame pixels per DOM pixel for ``frame``.
    def scale(self, frame: FrameBody) -> float: ...

    async def inspect(self, args: InspectArgs, frame: FrameBody | None = None) -> ReadbackBody: ...

    async def act(
        self,
        ctype: CommandType,
        args: dict[str, Any],
        frame: FrameBody | None,
        note: str,
        *,
        secure: bool | None = None,
        batch: str | None = None,
    ) -> ResultBody:
        """Send one command. ``secure`` (text only): whether the field is secure, None when
        not known; the trace keeps typed text only when it is known not to be (C-7).
        ``batch``: the C-2 batch to send it in (default: a batch of its own)."""
        ...

    async def wait_frame(self, after: FrameBody | None, within_s: float) -> None: ...


class Locator(Protocol):
    """A fast model that points at a named control on a frame (frame pixels), or None."""

    async def locate(self, frame: FrameBody, step: Step) -> tuple[int, int] | None: ...


@dataclass(frozen=True, slots=True)
class ChainTimings:
    check_s: float = 2.5
    poll_s: float = 0.15
    react_s: float = 0.3


@dataclass(slots=True)
class StepOutcome:
    step: Step
    ok: bool
    note: str
    grounded_by: str = ""
    ms: float = 0.0


@dataclass(slots=True)
class ChainReport:
    steps: Sequence[Step]
    outcomes: list[StepOutcome] = field(default_factory=list)
    reason: str = ""
    evidence: str = ""

    @property
    def done(self) -> int:
        return sum(1 for o in self.outcomes if o.ok)

    @property
    def ok(self) -> bool:
        return not self.reason

    def text(self) -> str:
        """The tool result Claude sees."""
        lines = []
        for i, o in enumerate(self.outcomes, 1):
            status = "ok" if o.ok else "FAILED"
            lines.append(f"{i}. {o.step.describe()} -> {status}: {o.note}")
        total = len(self.steps)
        if self.ok:
            head = f"All {total} steps ran and their checks held."
        else:
            left = total - len(self.outcomes)
            rest = f" Steps {len(self.outcomes) + 1}-{total} were not run." if left else ""
            head = f"Stopped at step {len(self.outcomes)} ({self.reason}).{rest}"
        text = head + "\n" + "\n".join(lines)
        if self.evidence:
            text += "\nEvidence: " + self.evidence
        return text + "\nThe screenshot shows the screen now."


class _Stop(Exception):
    def __init__(self, reason: str, note: str, evidence: str = "") -> None:
        super().__init__(note)
        self.reason, self.note, self.evidence = reason, note, evidence


class ChainRunner:
    """Runs named steps through an :class:`Actuator`; see the module docstring."""

    def __init__(
        self,
        locator: Locator | None = None,
        timings: ChainTimings | None = None,
        *,
        tree_kind: InspectKind = InspectKind.DOM,
    ) -> None:
        self._locator = locator
        self._t = timings or ChainTimings()
        #: The tree readback the target offers: DOM in a browser, accessibility on macOS.
        self._kind = tree_kind
        self._log_path = os.environ.get("ANYDIVE_CHAIN_LOG")

    async def run(self, steps: Sequence[Step], io: Actuator, run_id: str = "") -> ChainReport:
        report = ChainReport(steps)
        for i, step in enumerate(steps):
            t0 = time.monotonic()
            try:
                note, how = await self._step(step, io, last=i == len(steps) - 1)
            except _Stop as stop:
                ms = (time.monotonic() - t0) * 1000
                report.outcomes.append(StepOutcome(step, False, stop.note, ms=ms))
                report.reason, report.evidence = stop.reason, stop.evidence
                break
            ms = (time.monotonic() - t0) * 1000
            report.outcomes.append(StepOutcome(step, True, note, how, ms))
        self._log(run_id, report)
        return report

    # --- one step -----------------------------------------------------------------------------

    async def _step(self, step: Step, io: Actuator, *, last: bool = False) -> tuple[str, str]:
        how = ""
        secure = False
        if step.action == "press" and not step.target:
            await self._do(io, CommandType.PRESS, {"keys": to_w3c_keys(step.text)}, None, step)
        elif step.action == "type" and not step.target:
            # into whatever has the focus (a document, a dialog's name field): no click, and
            # no value check, as there is no named field to read back
            await self._do(io, CommandType.TEXT, {"text": step.text}, None, step, secure=None)
            if step.expect is None:
                if not last:
                    await io.wait_frame(io.latest_frame(), self._t.react_s)
                return "done", "focus"
        else:
            frame, target, how = await self._ground(step, io)
            await self._act(step, io, frame, target)
            secure = "secure" in target.states
        expect = step.expect
        # a secure field's value is never read back, so typing into one is not checked by value
        if expect is None and step.action == "type" and not secure:
            expect = Expect(value=step.text)
        if expect is None:
            if not last:  # after the last step the loop's settle waits for the screen
                await io.wait_frame(io.latest_frame(), self._t.react_s)
            return "done", how
        return await self._check(step, expect, io), how

    async def _ground(self, step: Step, io: Actuator) -> tuple[FrameBody | None, Candidate, str]:
        for attempt in range(2):
            frame = io.latest_frame()
            found = await self._find(step, io)
            if found.candidate is None and found.reason == "ambiguous":
                names = ", ".join(f"{c.role} {c.name!r} at {c.center}" for c in found.others[:5])
                raise _Stop(
                    "ambiguous",
                    f"{len(found.others)} controls match {step.target!r}",
                    f"{names}. Set near to text next to the one you mean.",
                )
            if found.candidate is None:
                return await self._model_ground(step, io, frame)
            target = found.candidate
            if "offscreen" not in target.states:
                return frame, self._to_frame(target, io, frame), "dom"
            if attempt == 0:
                await self._scroll_to(target, io, frame, step)
        raise _Stop("offscreen", f"{step.target!r} stayed off screen after scrolling")

    async def _find(self, step: Step, io: Actuator) -> Pick:
        # Accessibility roles are the target's own (AXButton), so only the label filters there.
        use_role = step.role and self._kind is InspectKind.DOM
        query = (
            InspectQuery(name=step.target, role=step.role)
            if use_role
            else InspectQuery(name=step.target)
        )
        nodes = await self._tree(io, query)
        found = pick(nodes, step)
        if found.candidate is None and use_role:  # the role may be wrong; the label decides
            nodes = await self._tree(io, InspectQuery(name=step.target))
            found = pick(nodes, step)
        if found.reason == "ambiguous" and step.near:
            near = await self._tree(io, InspectQuery(name=step.near))
            found = pick(nodes, step, near)
        return found

    async def _model_ground(
        self, step: Step, io: Actuator, frame: FrameBody | None
    ) -> tuple[FrameBody | None, Candidate, str]:
        if self._locator is None or frame is None:
            raise _Stop("not_found", f"no visible control named {step.target!r}")
        point = await self._locator.locate(frame, step)
        if point is None:
            raise _Stop("not_found", f"no visible control named {step.target!r} (model)")
        scale = io.scale(frame) or 1.0
        dom = (round(point[0] / scale), round(point[1] / scale))
        box = Region(
            x=max(0, point[0] - _HIT_BOX),
            y=max(0, point[1] - _HIT_BOX),
            width=2 * _HIT_BOX + 1,
            height=2 * _HIT_BOX + 1,
        )
        args = InspectArgs(kind=self._kind, region=box, max_nodes=50)
        rb = await self._inspect(io, args, frame)
        names = hit_names(rb.payload.get("nodes") or [], dom)
        if not label_matches(names, step.target):
            shown = ", ".join(repr(n) for n in names[:4]) or "nothing named"
            raise _Stop("hit_mismatch", f"the point for {step.target!r} is on {shown}")
        cand = Candidate("model", step.target, point[0], point[1], 1, 1)
        return frame, cand, "model"

    async def _scroll_to(
        self, target: Candidate, io: Actuator, frame: FrameBody | None, step: Step
    ) -> None:
        if frame is None:
            raise _Stop("offscreen", f"{step.target!r} is off screen")
        scale = io.scale(frame) or 1.0
        cx, cy = frame.width // 2, frame.height // 2
        dy = round(target.center[1] * scale - cy)
        await self._do(io, CommandType.SCROLL, {"x": cx, "y": cy, "dx": 0, "dy": dy}, frame, step)
        await io.wait_frame(frame, self._t.react_s)

    def _to_frame(self, c: Candidate, io: Actuator, frame: FrameBody | None) -> Candidate:
        scale = io.scale(frame) if frame is not None else 1.0
        x, y = c.center
        return Candidate(
            c.role, c.name, round(x * scale), round(y * scale), 1, 1, c.value, c.states
        )

    async def _act(
        self, step: Step, io: Actuator, frame: FrameBody | None, target: Candidate
    ) -> None:
        x, y = target.x, target.y
        role = target.role.lower()
        count = 3 if step.action == "type" and target.value and role != "combobox" else 1
        click = {"x": x, "y": y, "button": "left", "count": count}
        await self._do(io, CommandType.CLICK, click, frame, step)
        if step.action == "type":
            # a DOM-grounded field says whether it is secure; a model-pointed one does not
            secure = None if target.role == "model" else "secure" in target.states
            text = {"text": step.text}
            await self._do(io, CommandType.TEXT, text, None, step, secure=secure)
            if role == "combobox":
                await self._do(io, CommandType.PRESS, {"keys": ["Enter"]}, None, step)
        elif step.action == "press":
            await self._do(io, CommandType.PRESS, {"keys": to_w3c_keys(step.text)}, None, step)

    async def _do(
        self,
        io: Actuator,
        ctype: CommandType,
        args: dict[str, Any],
        frame: FrameBody | None,
        step: Step,
        *,
        secure: bool | None = None,
    ) -> None:
        note = step.describe()
        if ctype is CommandType.TEXT:
            result = await io.act(ctype, args, frame, note, secure=secure)
        else:
            result = await io.act(ctype, args, frame, note)
        if result.status is not ResultStatus.SUCCEEDED:
            raise _Stop(
                "action_failed",
                f"{ctype} {result.status}: {result.error_code or ''}".strip(),
            )

    # --- checks -------------------------------------------------------------------------------

    async def _check(self, step: Step, expect: Expect, io: Actuator) -> str:
        deadline = time.monotonic() + self._t.check_s
        seen = ""
        while True:
            ok, seen = await self._holds(step, expect, io)
            if ok:
                return f"checked: {expect.describe()}"
            if time.monotonic() >= deadline:
                break
            await io.wait_frame(io.latest_frame(), self._t.poll_s)
        raise _Stop("expect_failed", f"expected {expect.describe()}", seen)

    async def _holds(self, step: Step, expect: Expect, io: Actuator) -> tuple[bool, str]:
        if expect.text_visible is not None:
            want = expect.text_visible
            rb = await self._inspect(
                io, InspectArgs(kind=InspectKind.TEXT, query=InspectQuery(text=want))
            )
            text = str(rb.payload.get("text") or "")
            if _norm(want) in _norm(text):
                return True, ""
            whole = await self._inspect(io, InspectArgs(kind=InspectKind.TEXT))
            return False, "visible text: " + _clip(str(whole.payload.get("text") or ""), 400)
        if expect.url_contains is not None:
            rb = await self._inspect(
                io, InspectArgs(kind=InspectKind.TEXT, query=InspectQuery(text="⁣"))
            )
            url = rb.url or ""
            return expect.url_contains.lower() in url.lower(), f"URL is {url or 'unknown'}"
        nodes = await self._tree(io, InspectQuery(name=step.target))
        found = pick(nodes, step)
        if found.candidate is None:
            return False, f"{step.target!r} not found for the check"
        c = found.candidate
        if expect.value is not None:
            value = c.value or ""
            return _norm(expect.value) in _norm(value), f"value is {value!r}"
        checked = "checked" in c.states
        return checked == expect.checked, f"checked is {checked}"

    async def _tree(self, io: Actuator, query: InspectQuery) -> list[Mapping[str, Any]]:
        rb = await self._inspect(io, InspectArgs(kind=self._kind, query=query, max_nodes=60))
        nodes = rb.payload.get("nodes")
        return list(nodes) if isinstance(nodes, list) else []

    async def _inspect(
        self, io: Actuator, args: InspectArgs, frame: FrameBody | None = None
    ) -> ReadbackBody:
        try:
            return await io.inspect(args, frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise _Stop("readback_failed", f"readback failed: {exc}") from exc

    def _log(self, run_id: str, report: ChainReport) -> None:
        if not self._log_path:
            return
        row = {
            "run_id": run_id,
            "steps": len(report.steps),
            "done": report.done,
            "reason": report.reason or "ok",
            "grounded": [o.grounded_by for o in report.outcomes],
            "ms": [round(o.ms) for o in report.outcomes],
        }
        try:
            with open(self._log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            log.debug("chain log not written", exc_info=True)


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def _clip(s: str, n: int) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n] + " ..."
