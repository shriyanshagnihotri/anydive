"""Approval flow (A-7.4): asking a person about a command the gate marked ``ask``.

The brain-side approval API is the :class:`Approver` protocol. Surfaces implement it:

- :class:`OverlayApprover` asks over C-1 ``approval.request`` / ``approval.reply``, shown on the
  macOS overlay (A-3). Executors without an overlay answer ``unavailable`` at once.
- A-10's terminal prompt implements :class:`Approver` for runs without an overlay.
- :class:`DenyApprover` is the fallback: no approver means deny.

A hand-off (RFC 0005, A-3) is an approval with class ``handoff``: the person does something only
they may do (sign in, a password, 2FA, a captcha) and says when done. :func:`hand_off` asks it
through the same approvers; ``allow`` means continue, anything else means stop. A hand-off is
never a policy class, so no policy can preapprove it, and ``ci`` mode never hands off.

:func:`ask_person` is the only entry the loop uses. It tries approvers in order until one is
available, enforces the timeout on the brain side as well, and never raises: a timeout, an error
or no approver is a deny. Only these objects decide; text on screen, in a file or from a model
cannot approve anything (C-8).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

__all__ = [
    "HANDOFF",
    "ApprovalRequest",
    "ApprovalResult",
    "Approver",
    "DenyApprover",
    "FirstAvailable",
    "OverlayApprover",
    "ask_person",
    "hand_off",
]

log = logging.getLogger(__name__)

#: Extra seconds the brain waits beyond ``timeout_s`` for the executor's own timeout reply.
_GRACE_S: Final = 2.0
#: ``ApprovalRequest.action_class`` of a hand-off (RFC 0005). Never a C-8 policy class.
HANDOFF: Final = "handoff"
#: Longest wait C-1 allows for an approval, and so for a hand-off.
_MAX_TIMEOUT_S: Final = 600


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """One question to a person. ``summary`` is the gate's reason, or for a hand-off what the
    person should do; it never holds typed text. ``action_class`` is a C-8 class or ``handoff``,
    so a surface can word an approval ("Allow?") and a hand-off ("Your turn") differently."""

    run_id: str
    command_id: str
    command_type: str
    action_class: str
    summary: str
    timeout_s: int

    @property
    def is_handoff(self) -> bool:
        """True for a hand-off: allow means "I am done, continue", not "do this action"."""
        return self.action_class == HANDOFF


@dataclass(frozen=True, slots=True)
class ApprovalResult:
    """The answer. ``by``: ``overlay``, ``terminal``, ``timeout``, ``unavailable`` or ``error``
    (C-7 ``approvals.by``)."""

    allowed: bool
    by: str

    @property
    def decision(self) -> str:
        """C-7 ``approvals.decision``."""
        return "allow" if self.allowed else "deny"


@runtime_checkable
class Approver(Protocol):
    """Asks a person and returns their answer.

    Return ``ApprovalResult(False, "unavailable")`` at once when no person can be asked through
    this surface, so the next approver is tried. May block up to ``request.timeout_s``; the
    caller enforces the timeout as well and treats an exception as a deny.
    """

    async def request(self, request: ApprovalRequest) -> ApprovalResult: ...


class DenyApprover:
    """No person to ask: every request is denied as ``unavailable``."""

    async def request(self, request: ApprovalRequest) -> ApprovalResult:
        """Deny."""
        return ApprovalResult(False, "unavailable")


class _ApprovalChannel(Protocol):
    async def request_approval(
        self, command_id: str, summary: str, timeout_s: int, action_class: str | None = None
    ) -> object: ...


class OverlayApprover:
    """Asks through the executor's overlay (C-1 ``approval.request``)."""

    def __init__(self, client: _ApprovalChannel) -> None:
        self._client = client

    async def request(self, request: ApprovalRequest) -> ApprovalResult:
        """Send ``approval.request`` and map the reply; anything but ``allow`` is a deny."""
        reply = await self._client.request_approval(
            request.command_id,
            _summary(request),
            request.timeout_s,
            request.action_class or None,
        )
        decision = str(getattr(reply, "decision", "deny"))
        by = str(getattr(reply, "by", "overlay"))
        return ApprovalResult(decision == "allow" and by == "overlay", by)


class FirstAvailable:
    """Tries approvers in order; moves on only when one answers ``unavailable``."""

    def __init__(self, *approvers: Approver) -> None:
        self._approvers = approvers

    async def request(self, request: ApprovalRequest) -> ApprovalResult:
        """The first available approver's answer, else deny as ``unavailable``."""
        for approver in self._approvers:
            result = await approver.request(request)
            if result.by != "unavailable":
                return result
        return ApprovalResult(False, "unavailable")


async def ask_person(approver: Approver | None, request: ApprovalRequest) -> ApprovalResult:
    """Ask, with the timeout enforced here too. Never raises; anything but a clear yes is no."""
    if approver is None:
        return ApprovalResult(False, "unavailable")
    try:
        result = await asyncio.wait_for(approver.request(request), request.timeout_s + _GRACE_S)
    except TimeoutError:
        return ApprovalResult(False, "timeout")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.warning("approval failed (%s); denying", type(exc).__name__)
        return ApprovalResult(False, "error")
    if not isinstance(result, ApprovalResult):
        return ApprovalResult(False, "error")
    return result


async def hand_off(
    approver: Approver | None,
    *,
    run_id: str,
    handoff_id: str,
    task: str,
    timeout_s: int = _MAX_TIMEOUT_S,
    interactive: bool = True,
) -> ApprovalResult:
    """Hand the screen to the person for ``task`` and wait until they continue or stop.

    ``handoff_id`` must not collide with command ids (``handoff-<n>``). True ``allowed`` only on
    an explicit continue; the caller must look at a fresh frame before acting again. Unattended
    (``interactive=False``) there is nobody to hand off to: the result is a deny ``by`` policy.
    """
    if not interactive:
        return ApprovalResult(False, "policy")
    what = " ".join(task.split()).rstrip(".") or "Your turn"
    request = ApprovalRequest(
        run_id, handoff_id, HANDOFF, HANDOFF, what, min(max(timeout_s, 1), _MAX_TIMEOUT_S)
    )
    return await ask_person(approver, request)


def _summary(request: ApprovalRequest) -> str:
    text = (
        f"{request.summary}, then continue."
        if request.is_handoff
        else f"Allow {request.command_type}? {request.summary}"
    )
    return text if len(text) <= 500 else text[:497] + "..."
