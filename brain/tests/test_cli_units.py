"""CLI building blocks: assertions, trace store adapter, live output, policy, approvals."""

from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path

import pytest

from anydive.cli import policy
from anydive.cli.approval import (
    ApprovalAnswer,
    ApprovalRequest,
    ApprovingGate,
    TerminalApprover,
)
from anydive.cli.assertions import BadAssertion, assertion_from_mapping, parse_assertion
from anydive.cli.progress import LivePrinter, TeeSink, command_label
from anydive.cli.traces import brief, open_run_sink
from anydive.config import load_config
from anydive.interfaces import (
    AllowAllGate,
    Assertion,
    GateContext,
    GateDecision,
    GateVerdict,
    PlannedCommand,
)
from anydive.proto import Command, CommandState, CommandType, TraceEvent, TraceKind
from anydive.trace import TraceNotFound, export_jsonl, show_run

# --- assertions -------------------------------------------------------------------------------


def test_assertion_shorthand_and_json() -> None:
    assert parse_assertion("text_visible:Order confirmed") == Assertion(
        "text_visible", {"text": "Order confirmed"}
    )
    assert parse_assertion("url_is:http://x/#a").params == {"url": "http://x/#a"}
    got = parse_assertion('element_state:{"selector": "#p", "state": {"text": "Pro"}}')
    assert got == Assertion("element_state", {"selector": "#p", "state": {"text": "Pro"}})


@pytest.mark.parametrize(
    "bad", ["nokind", "colour:red", "element_state:Pro", "text_visible:", "http_json:{bad"]
)
def test_bad_assertions(bad: str) -> None:
    with pytest.raises(BadAssertion):
        parse_assertion(bad)


def test_assertion_from_mapping() -> None:
    assert assertion_from_mapping({"kind": "file_exists", "path": "out/x.txt"}).params == {
        "path": "out/x.txt"
    }
    with pytest.raises(BadAssertion):
        assertion_from_mapping({"kind": "vibes"})


# --- traces -----------------------------------------------------------------------------------


def _run_row(run_id: str, outcome: str) -> dict[str, object]:
    return {
        "run_id": run_id,
        "started_at": "2026-12-20T10:00:00+00:00",
        "target": "browser",
        "policy_hash": "p",
        "config_hash": "c",
        "outcome": outcome,
        "version": "0.0.0-test",
    }


def _rows(run_id: str) -> list[TraceEvent]:
    def ev(kind: TraceKind, row: dict[str, object]) -> TraceEvent:
        return TraceEvent(run_id=run_id, kind=kind, row=row)

    text = json.dumps({"text": "hunter2 sk-ant-abcdefghijklmnop"})
    return [
        ev(TraceKind.RUN, _run_row(run_id, "running")),
        ev(
            TraceKind.INSTRUCTION,
            {"run_id": run_id, "revision": 1, "source": "text", "text": "Order seats", "at_us": 0},
        ),
        ev(
            TraceKind.COMMAND,
            {"id": "c1", "batch": "b", "revision": 1, "type": "text", "args_json": text},
        ),
        ev(TraceKind.RESULT, {"id": "c1", "status": "failed", "error_code": "timeout"}),
        ev(
            TraceKind.MODEL_CALL,
            {
                "call_id": "m1",
                "role": "planner",
                "provider": "anthropic",
                "model": "m",
                "started_us": 1,
                "finished_us": 2,
                "cost_usd": 0.25,
            },
        ),
        ev(
            TraceKind.APPROVAL,
            {
                "command_id": "c1",
                "class": "submit_form",
                "requested_us": 3,
                "decided_us": 4,
                "decision": "deny",
                "by": "timeout",
            },
        ),
        ev(
            TraceKind.CHECK,
            {
                "check_id": "k1",
                "assertion_json": "{}",
                "kind": "text_visible",
                "started_us": 5,
                "finished_us": 6,
                "verdict": "pass",
            },
        ),
        ev(TraceKind.RUN, _run_row(run_id, "success")),
    ]


async def test_run_sink_feeds_a8_show_export_and_brief(tmp_path: Path) -> None:
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    sink = open_run_sink(cfg, "r1")
    for event in _rows("r1"):
        await sink.write(event)
    await sink.aclose()
    for event in _rows("r1"):
        event.decode_row()  # the fixture rows are valid C-7
    assert (tmp_path / "runs" / "r1" / "trace.db").is_file()
    exported = "\n".join(export_jsonl("last", tmp_path))
    assert "hunter2" not in exported and "sk-ant" not in exported
    assert "hunter2" in "\n".join(export_jsonl("r1", tmp_path, redact=False))
    data = brief(show_run("r", tmp_path))  # a unique prefix resolves
    assert (data["outcome"], data["target"], data["commands"]) == ("success", "browser", 1)
    assert data["cost_usd"] == 0.25
    assert data["approvals_denied"] == 1 and data["checks"][0]["verdict"] == "pass"
    assert "hunter2" not in json.dumps(data) and "roles" not in data


def test_run_sink_rejects_traversal_and_lookup_misses(tmp_path: Path) -> None:
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    for bad in ("../etc", "a/b", ".hidden", ""):
        with pytest.raises(ValueError):
            open_run_sink(cfg, bad)
    with pytest.raises(TraceNotFound):
        show_run("missing", tmp_path)


# --- live output ------------------------------------------------------------------------------


def test_live_printer_lines_never_show_typed_text() -> None:
    out = io.StringIO()
    printer = LivePrinter(out, color=False)
    for event in _rows("r"):
        printer(event)
    text = out.getvalue()
    assert "hunter2" not in text and "Order seats" not in text
    assert "step   1  Typing 31 characters" in text
    assert "failed (timeout)" in text
    assert "approval submit_form: deny by timeout" in text
    assert "check text_visible: pass" in text


def test_command_label_click() -> None:
    row = {
        "id": "c",
        "batch": "b",
        "revision": 1,
        "type": "click",
        "args_json": json.dumps({"x": 1, "y": 2, "button": "left", "count": 1}),
    }
    assert command_label(row) == "Clicking"
    assert command_label({"type": "bogus"}) == "bogus"


async def test_tee_sink_drops_a_failing_listener() -> None:
    seen: list[TraceKind] = []

    class Sink:
        async def write(self, event: TraceEvent) -> None:
            seen.append(event.kind)

    def broken(event: TraceEvent) -> None:
        raise RuntimeError("boom")

    calls: list[str] = []
    tee = TeeSink([Sink()], [broken, lambda e: calls.append(e.run_id)])
    for event in _rows("r")[:2]:
        await tee.write(event)
    assert seen == [TraceKind.RUN, TraceKind.INSTRUCTION]
    assert calls == ["r", "r"]


# --- policy -----------------------------------------------------------------------------------


def test_policy_without_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy, "_loader", lambda: None)
    assert isinstance(policy.load_gate(None, interactive=True), AllowAllGate)
    with pytest.raises(FileNotFoundError):
        policy.load_gate(tmp_path / "missing.yaml", interactive=True)
    path = tmp_path / "p.yaml"
    path.write_text("version: 1\n", encoding="utf-8")
    with pytest.raises(policy.PolicyUnavailable):
        policy.load_gate(path, interactive=True)


def test_policy_passes_through_to_a7(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[tuple[Path | None, str]] = []
    gate = AllowAllGate()

    def load_gate(path: Path | None, *, mode: str) -> AllowAllGate:
        got.append((path, mode))
        return gate

    monkeypatch.setattr(policy, "_loader", lambda: load_gate)
    path = tmp_path / "p.yaml"
    path.write_text("version: 1\n", encoding="utf-8")
    assert policy.load_gate(path, interactive=False) is gate
    assert got == [(path, "ci")]


# --- approvals --------------------------------------------------------------------------------


class AskGate:
    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        return GateDecision(GateVerdict.ASK, "submits a form", "submit_form")


class Answer:
    def __init__(self, allow: bool | None) -> None:
        self.allow = allow
        self.requests: list[ApprovalRequest] = []

    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer:
        self.requests.append(request)
        if self.allow is None:
            raise RuntimeError("prompt broke")
        return ApprovalAnswer(self.allow, "terminal")


def _planned(text: str = "secret words") -> PlannedCommand:
    return PlannedCommand(
        Command(
            id="c1",
            batch="b",
            revision=1,
            state=CommandState.READY,
            type=CommandType.TEXT,
            args={"text": text},
        )
    )


@pytest.mark.parametrize(
    ("allow", "verdict"),
    [(True, GateVerdict.ALLOW), (False, GateVerdict.DENY), (None, GateVerdict.DENY)],
)
async def test_approving_gate_turns_ask_into_the_answer(
    allow: bool | None, verdict: GateVerdict
) -> None:
    approver = Answer(allow)
    rows: list[tuple[str, bool]] = []

    async def record(req: ApprovalRequest, ans: ApprovalAnswer, a: int, d: int) -> None:
        rows.append((req.command_id, ans.allow))

    gate = ApprovingGate(AskGate(), approver, record=record)
    decision = await gate.review(_planned(), GateContext("r1"))
    assert decision.verdict is verdict
    assert decision.action_class == "submit_form"
    assert "secret words" not in approver.requests[0].summary
    assert rows == [("c1", bool(allow))]


async def test_approving_gate_leaves_ci_and_allow_alone() -> None:
    approver = Answer(True)
    ci = await ApprovingGate(AskGate(), approver).review(_planned(), GateContext("r", "ci"))
    assert ci.verdict is GateVerdict.ASK
    ok = await ApprovingGate(AllowAllGate(), approver).review(_planned(), GateContext("r"))
    assert ok.verdict is GateVerdict.ALLOW
    assert approver.requests == []


def _request(timeout: float = 5.0) -> ApprovalRequest:
    return ApprovalRequest("r", "c1", "submit_form", "submits a form", "Clicking", timeout)


@pytest.mark.parametrize(
    ("line", "allow"), [("y\n", True), ("YES\n", True), ("n\n", False), ("\n", False)]
)
async def test_terminal_approver_reads_one_line(line: str, allow: bool) -> None:
    out = io.StringIO()
    answer = await TerminalApprover(io.StringIO(line), out).approve(_request())
    assert answer == ApprovalAnswer(allow, "terminal")
    assert "Approve? [y/N]" in out.getvalue() and "submit_form" in out.getvalue()


async def test_terminal_approver_times_out_to_deny() -> None:
    read_fd, write_fd = os.pipe()
    try:
        with os.fdopen(read_fd, "r") as stdin:
            out = io.StringIO()
            answer = await TerminalApprover(stdin, out).approve(_request(timeout=0.2))
            assert answer == ApprovalAnswer(False, "timeout")
            assert "no answer: denied" in out.getvalue()
    finally:
        os.close(write_fd)


async def test_terminal_approver_reads_a_real_pipe() -> None:
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "r") as stdin:
        loop = asyncio.get_running_loop()
        loop.call_later(0.05, os.write, write_fd, b"y\n")
        answer = await TerminalApprover(stdin, io.StringIO()).approve(_request())
    os.close(write_fd)
    assert answer.allow
