"""Hand-offs in the loop (RFC 0005, ADR-0013 UX 4): the planner's ``hand_off`` tool and the
secrets rule both go through A-7's ``hand_off()``, against the mock executor."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, ctx, turn

from anydive.interfaces import GateContext, GateDecision, GateVerdict, PlannedCommand
from anydive.loop import AgentLoop, Budgets, LoopTimings, RunOutcome
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.loop.handoff import SECRET_TASK, HandOffs
from anydive.planner.claude import ClaudePlanner
from anydive.planner.tools import HAND_OFF_TOOL, planner_tools, system_prompt
from anydive.proto import (
    CaptureOptions,
    CommandType,
    ImageFormat,
    TraceEvent,
    TraceKind,
)
from anydive.proto import RunOutcome as Outcome
from anydive.safety.approval import ApprovalRequest, ApprovalResult

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, handoff_timeout_s=2)
FINISH = ("tf", "finish", {"outcome": "done", "reason": "finished"})
HAND_OFF = ("th", "hand_off", {"task": "Sign in to your bank"})


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-handoff"))


class Sink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def rows(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


class Terminal:
    """Stands in for A-10's terminal prompt."""

    def __init__(self, allow: bool) -> None:
        self.allow = allow
        self.asked: list[ApprovalRequest] = []

    async def request(self, request: ApprovalRequest) -> ApprovalResult:
        self.asked.append(request)
        return ApprovalResult(self.allow, "terminal")


class DenySecrets:
    """The secrets rule as the gate reports it: typing is ``type_secret``."""

    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        if cmd.command.type is CommandType.TEXT:
            return GateDecision(GateVerdict.DENY, "never allowed: type_secret", "type_secret")
        return GateDecision(GateVerdict.ALLOW, "ok")


async def run(
    mock_bin: Path,
    tmp_path: Path,
    provider: ScriptedProvider,
    script: dict[str, Any],
    **kw: Any,
) -> tuple[RunOutcome, Sink]:
    sink = Sink()
    async with mock_executor(mock_bin, tmp_path, script) as url:
        loop = AgentLoop(
            ClaudePlanner(provider, "scripted"),
            lambda: ExecutorClient(url, CAPTURE),
            trace=sink,
            budgets=Budgets(max_steps=6, max_minutes=1),
            timings=FAST,
            reconnect=ReconnectPolicy(attempts=2, base_delay_s=0.05),
            **kw,
        )
        outcome = await asyncio.wait_for(loop.run("Pay the bill"), 30)
    return outcome, sink


def tool_result(provider: ScriptedProvider, request: int) -> str:
    return str(provider.requests[request].messages[-1]["content"])


# --- the planner tool -------------------------------------------------------------------------


def test_the_planner_has_hand_off_and_is_told_to_use_it_for_secrets() -> None:
    assert HAND_OFF_TOOL in planner_tools()
    prompt = system_prompt("macos")
    assert "call hand_off" in prompt.lower() and "finish with outcome impossible." not in prompt


@pytest.mark.parametrize("target", ["browser", "macos"])
def test_hand_off_is_for_what_only_the_person_can_give_not_for_a_sign_in_button(
    target: str,
) -> None:
    """G-2 follow-up: Claude handed off at "Sign in again", which asks for nothing."""
    what = str(HAND_OFF_TOOL["description"]).lower()
    for needed in ("password", "code", "captcha", "passkey"):
        assert needed in what
    assert "press it yourself" in what and "signing in" not in what
    prompt = system_prompt(target).lower()
    assert "session that expired" in prompt and "press the button yourself" in prompt
    assert "hand off only if a password, code, captcha or passkey prompt then appears" in prompt
    assert "signing in, a password" not in prompt


def test_hand_off_maps_to_no_command_once_per_response() -> None:
    planner = ClaudePlanner(ScriptedProvider(), "scripted")
    first = planner._map("h1", "hand_off", {"task": "  Sign in\n to Mail "}, ctx(), None, None)
    again = planner._map("h2", "hand_off", {"task": "Solve the captcha"}, ctx(), None, None)
    empty = ClaudePlanner(ScriptedProvider(), "s")._map("h3", "hand_off", {}, ctx(), None, None)
    assert (first.local, first.commands, first.error) == ("handoff", (), None)
    assert again.error == "call hand_off once per response"
    assert empty.error is not None and "give a task" in empty.error
    assert planner.take_handoff() == "Sign in to Mail"
    assert planner.take_handoff() is None


# --- in the loop ------------------------------------------------------------------------------


async def test_overlay_continue_resumes_the_task(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(turn(HAND_OFF), turn(FINISH))
    term = Terminal(False)
    script = {"overlay": True, "approval": "allow"}
    outcome, sink = await run(mock_bin, tmp_path, provider, script, approver=term)
    assert outcome.success
    (row,) = sink.rows(TraceKind.APPROVAL)
    assert (row["command_id"], row["class"]) == ("handoff-1", "handoff")
    assert (row["decision"], row["by"]) == ("allow", "overlay")
    assert row["decided_us"] >= row["requested_us"]
    assert "The person finished and pressed continue (overlay)" in tool_result(provider, 1)
    assert term.asked == []
    assert outcome.metrics.approvals_requested == 1 and outcome.metrics.approvals_denied == 0


async def test_stop_on_the_card_ends_the_run(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(turn(HAND_OFF), turn(FINISH))
    script = {"overlay": True, "approval": "deny"}
    outcome, sink = await run(mock_bin, tmp_path, provider, script)
    assert outcome.outcome is Outcome.ABORTED
    assert outcome.reason == "the person stopped at the hand-off"
    assert sink.rows(TraceKind.APPROVAL)[0]["decision"] == "deny"
    assert len(provider.requests) == 1  # the planner is not asked again
    assert outcome.metrics.approvals_denied == 1


async def test_without_an_overlay_the_terminal_takes_it(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(turn(HAND_OFF), turn(FINISH))
    term = Terminal(True)
    outcome, sink = await run(mock_bin, tmp_path, provider, {"overlay": False}, approver=term)
    assert outcome.success
    (asked,) = term.asked
    assert asked.is_handoff and asked.command_id == "handoff-1"
    assert asked.summary == "Sign in to your bank"
    assert sink.rows(TraceKind.APPROVAL)[0]["by"] == "terminal"


async def test_nobody_answering_is_a_stop(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(turn(HAND_OFF), turn(FINISH))
    outcome, sink = await run(mock_bin, tmp_path, provider, {"overlay": False})
    assert outcome.outcome is Outcome.ABORTED
    assert outcome.reason == "nobody continued the hand-off (unavailable)"
    assert sink.rows(TraceKind.APPROVAL)[0]["by"] == "unavailable"


async def test_unattended_runs_never_hand_off(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(turn(HAND_OFF), turn(FINISH))
    term = Terminal(True)
    script = {"overlay": True, "approval": "allow"}
    outcome, sink = await run(
        mock_bin, tmp_path, provider, script, approver=term, interactive=False
    )
    assert outcome.outcome is Outcome.ABORTED and "nobody attends" in outcome.reason
    assert term.asked == []
    (row,) = sink.rows(TraceKind.APPROVAL)
    assert (row["class"], row["by"]) == ("handoff", "policy") and "decided_us" not in row
    assert outcome.metrics.approvals_requested == 0


async def test_the_secrets_rule_hands_off_instead_of_typing(mock_bin: Path, tmp_path: Path) -> None:
    typed = ("t1", "type", {"text": "hunter2-not-real"})
    provider = ScriptedProvider(turn(typed), turn(FINISH))
    term = Terminal(True)
    script = {"overlay": False}
    outcome, sink = await run(
        mock_bin, tmp_path, provider, script, approver=term, gate=DenySecrets()
    )
    assert outcome.success
    deny, handoff = sink.rows(TraceKind.APPROVAL)
    assert (deny["class"], deny["by"]) == ("type_secret", "policy")
    assert (handoff["class"], handoff["by"]) == ("handoff", "terminal")
    assert term.asked[0].summary == SECRET_TASK
    status = {r["id"]: r["status"] for r in sink.rows(TraceKind.RESULT)}
    texts = [c["id"] for c in sink.rows(TraceKind.COMMAND) if c["type"] == "text"]
    assert texts and all(status.get(cid) != "succeeded" for cid in texts)
    # the denied command has its own row (G-2: no result without a command), length only
    commands = {c["id"]: c for c in sink.rows(TraceKind.COMMAND)}
    assert set(status) <= set(commands)
    assert all(commands[cid]["args_json"] == '{"text_length": 16}' for cid in texts)
    assert all(commands[cid]["ready_us"] is None for cid in texts)
    assert "hunter2" not in str(sink.rows(TraceKind.COMMAND))
    note = tool_result(provider, 1)
    assert "the person entered it themselves" in note
    assert "safety policy blocked" not in note
    assert "hunter2" not in str(term.asked)


# --- bookkeeping ------------------------------------------------------------------------------


async def test_waiting_is_counted_and_the_secret_rule_only_asks_when_attended() -> None:
    class Slow:
        async def request(self, request: ApprovalRequest) -> ApprovalResult:
            await asyncio.sleep(0.05)
            return ApprovalResult(True, "overlay")

    offs = HandOffs("r", interactive=True, timeout_s=5)
    assert offs.on_deny("purchase") is False and offs.pending is None
    assert offs.on_deny("type_secret") is True
    assert offs.take("Sign in") == "Sign in" and offs.take(None) is None
    result, row = await offs.ask(Slow(), "Sign in", now_us=100)
    assert result.allowed and row["command_id"] == "handoff-1"
    assert offs.waited_ns >= 40_000_000
    assert HandOffs("r", interactive=False, timeout_s=5).on_deny("type_secret") is False
