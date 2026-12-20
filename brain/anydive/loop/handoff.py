"""Hand-offs in the loop (RFC 0005, ADR-0013 UX 4).

Some steps are for the person only: signing in, a password, a 2FA code, a captcha. The agent never
types a secret; it hands the screen over and waits until the person continues or stops. Two things
start a hand-off:

- the planner's ``hand_off`` tool (:data:`anydive.planner.tools.HAND_OFF_TOOL`), with its own
  wording of what the person should do;
- the secrets rule: the gate denied a command as ``type_secret`` (A-7.6). The command is withdrawn,
  never typed, and the person is asked to enter the secret themselves.

Both go through A-7's :func:`anydive.safety.approval.hand_off`: the overlay card first, then the
run's approver (A-10's terminal). The loop runs the hand-off between turns, never inside one, so
the person's input cannot cancel it, and its wait does not count against the time budget. Each one
is a C-7 ``approvals`` row with ``class: handoff``. Unattended (``ci``) runs never hand off.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Final

from anydive.safety.approval import HANDOFF, ApprovalResult, Approver, hand_off

__all__ = ["SECRET_CLASS", "SECRET_TASK", "HandOffs", "stop_reason"]

#: The C-8 class of the secrets rule.
SECRET_CLASS: Final = "type_secret"  # noqa: S105 - a class name, not a secret
#: What the card asks when the secrets rule stopped a command.
SECRET_TASK: Final = "Enter the password or code yourself"  # noqa: S105 - card text


@dataclass(slots=True)
class HandOffs:
    """The hand-offs of one run: a counter for ids, the time spent waiting, and the one the
    secrets rule asked for, until the loop runs it."""

    run_id: str
    interactive: bool
    timeout_s: int
    count: int = 0
    waited_ns: int = 0
    pending: str | None = None

    def on_deny(self, action_class: str | None) -> bool:
        """Record a hand-off when the secrets rule denied a command in an interactive run.
        True when one was recorded (the planner then gets no "blocked" note)."""
        if self.interactive and action_class == SECRET_CLASS:
            self.pending = SECRET_TASK
            return True
        return False

    def take(self, asked: str | None) -> str | None:
        """The task of the next hand-off: the planner's, else the secrets rule's; once."""
        task = asked or self.pending
        self.pending = None
        return task

    async def ask(
        self, approver: Approver, task: str, now_us: int
    ) -> tuple[ApprovalResult, dict[str, Any]]:
        """Hand off and wait. Returns the answer and its C-7 ``approvals`` row."""
        self.count += 1
        handoff_id = f"handoff-{self.count}"
        started = time.monotonic_ns()
        result = await hand_off(
            approver,
            run_id=self.run_id,
            handoff_id=handoff_id,
            task=task,
            timeout_s=self.timeout_s,
            interactive=self.interactive,
        )
        waited = time.monotonic_ns() - started
        self.waited_ns += waited
        row: dict[str, Any] = {
            "command_id": handoff_id,
            "class": HANDOFF,
            "requested_us": now_us,
            "decision": result.decision,
            "by": result.by,
        }
        if result.by != "policy":
            row["decided_us"] = now_us + waited // 1000
        return result, row


def stop_reason(result: ApprovalResult) -> str:
    """Why the run ends after a hand-off that did not continue."""
    if result.by == "policy":
        return "a step needs the person (hand-off), and nobody attends this run"
    if result.by in ("overlay", "terminal"):
        return "the person stopped at the hand-off"
    return f"nobody continued the hand-off ({result.by})"
