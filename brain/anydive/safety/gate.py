"""``PolicyGate``: the C-6 ``Gate`` backed by a C-8 policy (A-7.1, A-7.2, A-7.6).

For each proposed command: probe the target (element under the pointer, focused field, page
URL), classify by rules, let the risk check tighten an unclassified command, then map the
classes to allow, ask or deny through the policy. ``review`` never raises: any internal error is
a deny (D-9).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

from anydive.interfaces import GateContext, GateDecision, GateVerdict, PlannedCommand
from anydive.proto import Command, CommandType
from anydive.safety.classify import Classification, Facts, classify
from anydive.safety.policy import ActionClass, Policy, load_policy
from anydive.safety.probe import needs_probe, probe

__all__ = ["SEVERITY", "PolicyGate", "RiskAssessor", "RiskFinding", "decide"]

log = logging.getLogger(__name__)
A = ActionClass

#: Most severe first; the decision names the first class that drove it.
SEVERITY: Final = (
    A.TYPE_SECRET,
    A.SECURITY_SETTINGS,
    A.LEAVE_ALLOWLIST,
    A.PURCHASE,
    A.DELETE,
    A.PERMISSION_CHANGE,
    A.SEND_MESSAGE,
    A.SUBMIT_FORM,
)

#: Commands that act on the target and whose effect the rules may not know (risk check).
_ACTING: Final = frozenset(
    {CommandType.CLICK, CommandType.DRAG, CommandType.TEXT, CommandType.PRESS}
)


@dataclass(frozen=True, slots=True)
class RiskFinding:
    """What the risk check adds. Classes only; it can never remove one (C-8)."""

    classes: Mapping[ActionClass, str]


class RiskAssessor(Protocol):
    """A-7.3: a short model call for commands the rules cannot classify. Must not raise."""

    async def assess(
        self, command: Command, facts: Facts, rules: Classification, ctx: GateContext
    ) -> RiskFinding: ...


def decide(
    classes: Mapping[ActionClass, str],
    policy: Policy,
    *,
    mode: str,
    host: str | None = None,
    app: str | None = None,
    forced_deny: str = "",
) -> GateDecision:
    """Map classes to a C-8 decision. Deny beats ask beats allow; ``ci`` turns ask into deny
    unless preapproved; a preapproval never lifts a denied class."""
    if forced_deny:
        return GateDecision(GateVerdict.DENY, forced_deny, str(A.LEAVE_ALLOWLIST))
    ordered = sorted(classes, key=SEVERITY.index)
    denied = [c for c in ordered if c in policy.deny]
    if denied:
        c = denied[0]
        return GateDecision(GateVerdict.DENY, f"never allowed: {c} ({classes[c]})", str(c))
    asked = [c for c in ordered if c in policy.ask and not policy.preapproves(c, app, host)]
    if not asked:
        pre = [str(c) for c in ordered]
        why = f"preapproved: {', '.join(pre)}" if pre else "no consequential action found"
        return GateDecision(GateVerdict.ALLOW, why, pre[0] if pre else None)
    c = asked[0]
    why = f"{c}: {classes[c]}"
    if mode == "ci" or policy.mode == "ci":
        return GateDecision(GateVerdict.DENY, f"needs a person, none in ci mode: {why}", str(c))
    return GateDecision(GateVerdict.ASK, why, str(c))


class PolicyGate:
    """The C-6 ``Gate`` for a C-8 policy. One instance may serve many runs."""

    def __init__(
        self,
        policy: Policy,
        *,
        risk: RiskAssessor | None = None,
        probe_timeout_s: float = 5.0,
    ) -> None:
        self.policy = policy
        self._risk = risk
        self._probe_timeout_s = probe_timeout_s

    def probes(self, ctype: CommandType) -> bool:
        """True when ``review`` may read the target before deciding on this command type. The
        loop then holds back the command's announcement, which would block that read."""
        return self.policy.probe and ctype in _ACTING

    def drain_model_calls(self) -> list[Any]:
        """The risk check's model calls since the last drain (the loop traces and bills them)."""
        drain = getattr(self._risk, "drain_model_calls", None)
        calls = drain() if callable(drain) else None
        return calls if isinstance(calls, list) else []

    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        """Allow, ask or deny ``cmd``. Never raises; an internal error is a deny."""
        try:
            return await self._review(cmd.command, ctx)
        except Exception as exc:
            log.exception("safety gate error; denying")
            return GateDecision(
                GateVerdict.DENY, f"the safety gate failed ({type(exc).__name__}); denied", None
            )

    async def _review(self, command: Command, ctx: GateContext) -> GateDecision:
        facts = Facts()
        if self.policy.probe and ctx.session is not None and needs_probe(command):
            facts = await probe(command, ctx.session, self._probe_timeout_s)
        if not facts.url:
            facts = _with_known_url(facts, ctx)
        rules = classify(command, facts, self.policy)
        classes = dict(rules.reasons)
        acting = command.type in _ACTING and not rules.forced_deny
        if self._risk is not None and acting and not rules.known:
            finding = await self._risk.assess(command, facts, rules, ctx)
            for c, why in finding.classes.items():
                classes.setdefault(c, why)
        return decide(
            classes,
            self.policy,
            mode=ctx.mode,
            host=_host_of(command, facts),
            app=_app_of(command) or ctx.app,
            forced_deny=rules.forced_deny,
        )


def _with_known_url(facts: Facts, ctx: GateContext) -> Facts:
    """Fall back to the newest URL any readback of this turn reported (RFC 0004)."""
    for rb in reversed(list(ctx.readbacks)):
        if rb.url:
            return Facts(facts.probed, rb.url, facts.pointed, facts.focused)
    return facts


def _host_of(command: Command, facts: Facts) -> str | None:
    if command.type is CommandType.LAUNCH:
        url = (command.args or {}).get("url")
        return urlsplit(url).hostname if isinstance(url, str) else None
    return urlsplit(facts.url).hostname if facts.url else None


def _app_of(command: Command) -> str | None:
    app = (command.args or {}).get("app") if command.type is CommandType.LAUNCH else None
    return app if isinstance(app, str) else None


def load_gate(
    path: str | Path | None = None, *, mode: str | None = None, risk: RiskAssessor | None = None
) -> PolicyGate:
    """The gate for a policy file: :func:`~anydive.safety.policy.load_policy` (``path``, else
    ``ANYDIVE_POLICY``, else the packaged default), wrapped in a :class:`PolicyGate`. ``mode="ci"``
    tightens the policy. Raises :class:`~anydive.safety.policy.PolicyError` for a bad file."""
    return PolicyGate(load_policy(path, mode=mode), risk=risk)
