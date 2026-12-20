"""A-7.4 approval flow: the Approver API, and the policy gate in the loop against the mock
executor (probe before acting, overlay, terminal fallback, timeout and ci as deny)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn
from a7_helpers import node

from anydive.loop import AgentLoop, Budgets, LoopTimings, RunOutcome
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.planner.claude import ClaudePlanner
from anydive.proto import CaptureOptions, ImageFormat, TraceEvent, TraceKind
from anydive.safety import PolicyGate, load_policy
from anydive.safety.approval import (
    HANDOFF,
    ApprovalRequest,
    ApprovalResult,
    DenyApprover,
    FirstAvailable,
    OverlayApprover,
    ask_person,
    hand_off,
)

REPO = Path(__file__).resolve().parents[2]
DEFAULT = load_policy(REPO / "policy" / "default.yaml")
CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, approval_timeout_s=2)
FINISH = ("tf", "finish", {"outcome": "done", "reason": "finished"})
REQ = ApprovalRequest("r", "c1", "click", "purchase", "the control is labelled 'Pay'", 1)


class Terminal:
    """Stands in for A-10's terminal prompt."""

    def __init__(self, allow: bool, delay_s: float = 0.0) -> None:
        self.allow, self.delay_s = allow, delay_s
        self.asked: list[ApprovalRequest] = []

    async def request(self, request: ApprovalRequest) -> ApprovalResult:
        self.asked.append(request)
        await asyncio.sleep(self.delay_s)
        return ApprovalResult(self.allow, "terminal")


class Broken:
    async def request(self, request: ApprovalRequest) -> ApprovalResult:
        raise RuntimeError("prompt crashed")


# --- the Approver API -------------------------------------------------------------------------


async def test_no_approver_is_deny() -> None:
    assert await ask_person(None, REQ) == ApprovalResult(False, "unavailable")
    assert await ask_person(DenyApprover(), REQ) == ApprovalResult(False, "unavailable")


async def test_first_available_skips_unavailable_surfaces() -> None:
    t = Terminal(True)
    assert await ask_person(FirstAvailable(DenyApprover(), t), REQ) == ApprovalResult(
        True, "terminal"
    )
    assert t.asked == [REQ]


async def test_timeout_and_errors_are_deny() -> None:
    slow = Terminal(True, delay_s=10)
    assert await ask_person(slow, REQ) == ApprovalResult(False, "timeout")
    assert await ask_person(Broken(), REQ) == ApprovalResult(False, "error")


async def test_overlay_maps_replies_and_only_an_overlay_allow_counts() -> None:
    class Client:
        def __init__(self, decision: str, by: str) -> None:
            self.reply = type("R", (), {"decision": decision, "by": by})()
            self.sent: list[tuple[Any, ...]] = []

        async def request_approval(self, *args: Any) -> object:
            self.sent.append(args)
            return self.reply

    c = Client("allow", "overlay")
    assert await OverlayApprover(c).request(REQ) == ApprovalResult(True, "overlay")
    assert c.sent[0][1].startswith("Allow click?")
    assert await OverlayApprover(Client("deny", "unavailable")).request(REQ) == ApprovalResult(
        False, "unavailable"
    )
    assert not (await OverlayApprover(Client("allow", "timeout")).request(REQ)).allowed


# --- in the loop, against the mock executor ---------------------------------------------------


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-a7"))


class Sink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def rows(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


def screen(*, overlay: bool, approval: str = "timeout") -> dict[str, Any]:
    pay = node("form", "Checkout", (0, 0, 800, 600), node("button", "Pay now", (600, 380, 100, 40)))
    return {
        "overlay": overlay,
        "approval": approval,
        "url": "http://127.0.0.1:8000/shop.html",
        "readbacks": {"dom": {"nodes": [pay]}},
    }


async def run_pay(
    mock_bin: Path, tmp_path: Path, script: dict[str, Any], **kw: Any
) -> tuple[RunOutcome, Sink, ScriptedProvider]:
    provider = ScriptedProvider(
        turn(("t1", "left_click", {"coordinate": [640, 400]})), turn(FINISH)
    )
    sink = Sink()
    async with mock_executor(mock_bin, tmp_path, script) as url:
        loop = AgentLoop(
            ClaudePlanner(provider, "scripted"),
            lambda: ExecutorClient(url, CAPTURE),
            trace=sink,
            budgets=Budgets(max_steps=5, max_minutes=1),
            timings=FAST,
            reconnect=ReconnectPolicy(attempts=2, base_delay_s=0.05),
            gate=PolicyGate(DEFAULT),
            **kw,
        )
        outcome = await asyncio.wait_for(loop.run("Look at the shop"), 30)
    return outcome, sink, provider


def ran(sink: Sink) -> list[str]:
    results = {r["id"]: r["status"] for r in sink.rows(TraceKind.RESULT)}
    return [c["type"] for c in sink.rows(TraceKind.COMMAND) if results.get(c["id"]) == "succeeded"]


async def test_no_overlay_and_no_approver_denies_and_tells_the_planner(
    mock_bin: Path, tmp_path: Path
) -> None:
    outcome, sink, provider = await run_pay(mock_bin, tmp_path, screen(overlay=False))
    assert outcome.success
    assert "click" not in ran(sink)
    (row,) = sink.rows(TraceKind.APPROVAL)
    assert (row["class"], row["decision"], row["by"]) == ("purchase", "deny", "unavailable")
    note = str(provider.requests[1].messages[-1]["content"])
    assert "safety policy blocked" in note
    assert sink.rows(TraceKind.RUN)[0]["policy_hash"] == DEFAULT.digest


async def test_terminal_approver_answers_without_an_overlay(mock_bin: Path, tmp_path: Path) -> None:
    term = Terminal(True)
    outcome, sink, _ = await run_pay(mock_bin, tmp_path, screen(overlay=False), approver=term)
    assert outcome.success and "click" in ran(sink)
    assert sink.rows(TraceKind.APPROVAL)[0]["by"] == "terminal"
    assert term.asked[0].action_class == "purchase" and "Pay now" in term.asked[0].summary


async def test_overlay_allow_runs_the_command(mock_bin: Path, tmp_path: Path) -> None:
    term = Terminal(False)
    script = screen(overlay=True, approval="allow")
    outcome, sink, _ = await run_pay(mock_bin, tmp_path, script, approver=term)
    assert outcome.success and "click" in ran(sink)
    assert sink.rows(TraceKind.APPROVAL)[0]["by"] == "overlay"
    assert term.asked == []


async def test_overlay_timeout_is_deny(mock_bin: Path, tmp_path: Path) -> None:
    _, sink, _ = await run_pay(mock_bin, tmp_path, screen(overlay=True, approval="timeout"))
    assert "click" not in ran(sink)
    assert sink.rows(TraceKind.APPROVAL)[0]["decision"] == "deny"


async def test_ci_never_waits_on_a_person(mock_bin: Path, tmp_path: Path) -> None:
    term = Terminal(True)
    script = screen(overlay=True, approval="allow")
    outcome, sink, _ = await run_pay(mock_bin, tmp_path, script, approver=term, interactive=False)
    assert "click" not in ran(sink) and term.asked == []
    assert sink.rows(TraceKind.APPROVAL)[0]["by"] == "policy"
    assert outcome.metrics.approvals_requested == 0


# --- hand-off (RFC 0005) ----------------------------------------------------------------------


async def test_handoff_goes_through_the_approvers_with_its_class() -> None:
    term = Terminal(True)
    result = await hand_off(term, run_id="r", handoff_id="handoff-1", task="Sign in to the bank.")
    assert result == ApprovalResult(True, "terminal")
    (req,) = term.asked
    assert req.is_handoff and req.action_class == HANDOFF and req.summary == "Sign in to the bank"


async def test_handoff_without_a_person_or_unattended_is_stop() -> None:
    assert not (await hand_off(None, run_id="r", handoff_id="h", task="x")).allowed
    term = Terminal(True)
    r = await hand_off(term, run_id="r", handoff_id="h", task="x", interactive=False)
    assert r == ApprovalResult(False, "policy") and term.asked == []


async def test_handoff_overlay_summary_is_not_worded_as_an_approval() -> None:
    sent: list[tuple[Any, ...]] = []

    class Client:
        async def request_approval(self, *args: Any) -> object:
            sent.append(args)
            return type("R", (), {"decision": "allow", "by": "overlay"})()

    r = await hand_off(OverlayApprover(Client()), run_id="r", handoff_id="handoff-1", task="Log in")
    assert r.allowed
    assert sent[0] == ("handoff-1", "Log in, then continue.", 600, "handoff")


@pytest.mark.parametrize("field", ["ask", "deny", "preapproved"])
def test_no_policy_can_name_handoff(field: str) -> None:
    from anydive.safety import PolicyError, parse_policy

    with pytest.raises(PolicyError, match="always needs a person"):
        parse_policy({"version": 1, field: ["handoff"]})


def test_cli_approving_gate_keeps_the_policy_and_probes() -> None:
    """A-10's ApprovingGate wraps the policy gate; the run still sees its policy and probes."""
    from anydive.cli.approval import ApprovingGate, TerminalApprover
    from anydive.loop.run import _resolve_policy
    from anydive.proto import CommandType
    from anydive.safety import load_gate

    inner = load_gate(REPO / "policy" / "default.yaml")
    gate = ApprovingGate(inner, TerminalApprover())
    assert gate.policy is inner.policy
    assert gate.probes(CommandType.CLICK) and not gate.probes(CommandType.WAIT)
    pol = _resolve_policy(None, gate, False)
    assert pol is not None and pol.mode == "ci" and pol.digest == inner.policy.digest


def test_run_uses_the_configured_policy_path(tmp_path: Path) -> None:
    from anydive.interfaces import AllowAllGate
    from anydive.loop.run import _resolve_policy

    src = (REPO / "policy" / "ci.yaml").read_text("utf-8")
    custom = tmp_path / "p.yaml"
    custom.write_text(src.replace("max_steps: 40", "max_steps: 7"), "utf-8")
    pol = _resolve_policy(None, None, True, custom)
    assert pol is not None and pol.source == str(custom) and pol.budgets.max_steps == 7
    # An explicit policy wins over the configured one; a gate without a policy gets none.
    given = _resolve_policy(REPO / "policy" / "default.yaml", None, True, custom)
    assert given is not None and given.source.endswith("default.yaml")
    assert _resolve_policy(None, AllowAllGate(), True, custom) is None
    unattended = _resolve_policy(None, None, False, custom)
    assert unattended is not None and unattended.mode == "ci"


class FastRole(ClaudePlanner):
    """A planner whose turns the fast model took (A-6.9 ``turn_role``)."""

    turn_role = "fast"


@pytest.mark.parametrize("kind", ["fast", "repair"])
async def test_fast_and_repair_turns_go_through_the_gate(
    kind: str, mock_bin: Path, tmp_path: Path
) -> None:
    """Whichever model takes the turn (fast planner, Claude repair), the gate reviews it."""
    provider = ScriptedProvider(
        turn(("t1", "left_click", {"coordinate": [640, 400]})), turn(FINISH)
    )
    planner = (FastRole if kind == "fast" else ClaudePlanner)(provider, "scripted")
    sink = Sink()
    async with mock_executor(mock_bin, tmp_path, screen(overlay=False)) as url:
        loop = AgentLoop(
            planner,
            lambda: ExecutorClient(url, CAPTURE),
            trace=sink,
            budgets=Budgets(max_steps=5, max_minutes=1),
            timings=FAST,
            reconnect=ReconnectPolicy(attempts=2, base_delay_s=0.05),
            gate=PolicyGate(DEFAULT),
            interactive=False,
        )
        if kind == "repair":
            loop._repairs = 1  # a repair is under way: the planner turn is Claude's repair
        await asyncio.wait_for(loop.run("Look at the shop"), 30)
    assert "click" not in ran(sink)
    (row,) = sink.rows(TraceKind.APPROVAL)
    assert (row["class"], row["decision"], row["by"]) == ("purchase", "deny", "policy")
    roles = {r["role"] for r in sink.rows(TraceKind.MODEL_CALL)}
    # a repair turn is traced as "repair" once A-6's RFC adds that role, "planner" until then
    assert ("fast" in roles) if kind == "fast" else bool(roles & {"repair", "planner"})


class CostlyGate:
    """Allows everything; reports one gate model call per review (A-7.3 risk check)."""

    def __init__(self) -> None:
        self.pending: list[Any] = []

    async def review(self, cmd: Any, ctx: Any) -> Any:
        from anydive.interfaces import GateDecision, GateVerdict
        from anydive.judge.calls import CallLog, JudgeCall

        now = CallLog.now()
        self.pending.append(JudgeCall("anthropic", "haiku", now, now, 900, 0, 20, 0.6))
        return GateDecision(GateVerdict.ALLOW, "ok")

    def drain_model_calls(self) -> list[Any]:
        calls, self.pending = self.pending, []
        return calls


async def test_gate_model_calls_are_traced_and_billed(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(("t1", "left_click", {"coordinate": [640, 400]})), turn(FINISH)
    )
    sink = Sink()
    async with mock_executor(mock_bin, tmp_path, screen(overlay=False)) as url:
        loop = AgentLoop(
            ClaudePlanner(provider, "scripted"),
            lambda: ExecutorClient(url, CAPTURE),
            trace=sink,
            budgets=Budgets(max_steps=5, max_minutes=1, max_cost_usd=0.5),
            timings=FAST,
            reconnect=ReconnectPolicy(attempts=2, base_delay_s=0.05),
            gate=CostlyGate(),
        )
        outcome = await asyncio.wait_for(loop.run("Look at the shop"), 30)
    gate_rows = [r for r in sink.rows(TraceKind.MODEL_CALL) if r["role"] == "gate"]
    assert gate_rows and gate_rows[0]["cost_usd"] == 0.6 and gate_rows[0]["model"] == "haiku"
    assert outcome.metrics.cost_usd >= 0.6
    # the gate's call alone passes the 0.5 USD budget: the run stops before planning again
    assert outcome.outcome.value == "aborted" and "cost budget" in outcome.reason
