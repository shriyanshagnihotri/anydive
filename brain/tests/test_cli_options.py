"""CLI fixes from A-11's docs review: Chrome pass-through, approval timeout from the policy,
the no-terminal denial, the bench's runtime dependency and the voice help text."""

from __future__ import annotations

import argparse
import io
import tomllib
from pathlib import Path
from typing import Any

import pytest

from anydive.cli import commands, doctor, main
from anydive.cli.approval import (
    NO_TERMINAL,
    ApprovalAnswer,
    ApprovalRequest,
    ApprovingGate,
    NoTerminalApprover,
    TerminalApprover,
)
from anydive.interfaces import (
    GateContext,
    GateDecision,
    GateVerdict,
    PlannedCommand,
)
from anydive.proto import Command, CommandState, CommandType

BRAIN = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_chrome_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in doctor.CHROME_VARS:
        monkeypatch.delenv(name, raising=False)


# --- 1. Chrome path --------------------------------------------------------------------------


def test_chrome_from_env_prefers_anydive_chrome() -> None:
    assert doctor.chrome_from_env({}) is None
    assert doctor.chrome_from_env({"CHROME": "/a"}) == ("CHROME", "/a")
    both = {"CHROME": "/a", "ANYDIVE_CHROME": "/b"}
    assert doctor.chrome_from_env(both) == ("ANYDIVE_CHROME", "/b")


def test_doctor_fails_a_chrome_variable_that_names_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHROME", str(tmp_path / "missing"))
    check = doctor._browser("browser")
    assert check.status is doctor.Status.FAIL and "CHROME" in check.detail
    real = tmp_path / "chrome"
    real.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("CHROME", str(real))
    ok = doctor._browser("browser")
    assert ok.status is doctor.Status.OK and "passed to the executor" in ok.detail


def _start_args(**extra: Any) -> argparse.Namespace:
    base: dict[str, Any] = {
        "action": "start",
        "target": "browser",
        "port": None,
        "headed": False,
        "target_opt": [],
        "executor_bin": None,
        "json": False,
    }
    return argparse.Namespace(**(base | extra))


@pytest.fixture
def started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    seen: list[dict[str, str]] = []
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.setattr(commands, "find_binary", lambda name, explicit=None: tmp_path / "x")
    monkeypatch.setattr("anydive.cli.executor.read_state", lambda cfg, target: None)

    def fake_start(cfg: Any, target: str, binary: Path, **kw: Any) -> Any:
        seen.append(dict(kw["target_opts"]))
        raise RuntimeError("stop here")

    monkeypatch.setattr("anydive.cli.executor.start", fake_start)
    return seen


def test_executor_start_passes_the_chrome_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started: list[dict[str, str]]
) -> None:
    chrome = tmp_path / "chrome"
    chrome.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("ANYDIVE_CHROME", str(chrome))
    commands.cmd_executor(_start_args())
    assert started[-1] == {"headless": "true", "chrome": str(chrome)}
    commands.cmd_executor(_start_args(target_opt=["chrome=/explicit"]))
    assert started[-1]["chrome"] == "/explicit"  # an explicit option wins


def test_executor_start_refuses_a_chrome_variable_that_names_no_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    started: list[dict[str, str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CHROME", str(tmp_path / "missing"))
    assert commands.cmd_executor(_start_args()) == 2
    assert started == [] and "CHROME" in capsys.readouterr().err


# --- 2. approval timeout from the policy ---------------------------------------------------


class _Policy:
    approval_timeout_s = 10


class AskWithPolicy:
    policy = _Policy()

    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        return GateDecision(GateVerdict.ASK, "submits a form", "submit_form")


class Recorder:
    def __init__(self) -> None:
        self.requests: list[ApprovalRequest] = []

    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer:
        self.requests.append(request)
        return ApprovalAnswer(False, "terminal")


def _planned() -> PlannedCommand:
    return PlannedCommand(
        Command(
            id="c1",
            batch="b",
            revision=1,
            state=CommandState.READY,
            type=CommandType.CLICK,
            args={"x": 1, "y": 2},
        )
    )


async def test_approval_timeout_comes_from_the_policy() -> None:
    rec = Recorder()
    gate = ApprovingGate(AskWithPolicy(), rec)
    await gate.review(_planned(), GateContext("r"))
    assert gate.timeout_s == 10 and rec.requests[0].timeout_s == 10
    explicit = ApprovingGate(AskWithPolicy(), rec, timeout_s=3)
    assert explicit.timeout_s == 3


async def test_approval_timeout_defaults_to_30_without_a_policy() -> None:
    class Ask:
        async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
            return GateDecision(GateVerdict.ASK, "r", None)

    assert ApprovingGate(Ask(), Recorder()).timeout_s == 30


async def test_terminal_prompt_shows_the_policy_timeout() -> None:
    out = io.StringIO()
    approver = TerminalApprover(stdin=io.StringIO("y\n"), out=out)
    request = ApprovalRequest("r", "c1", "submit_form", "why", "Clicking", 10)
    assert (await approver.approve(request)).allow
    assert "(10 s)" in out.getvalue()


# --- 3. no terminal ------------------------------------------------------------------------


async def test_no_terminal_denies_and_says_why() -> None:
    out = io.StringIO()
    gate = ApprovingGate(AskWithPolicy(), NoTerminalApprover(out=out))
    decision = await gate.review(_planned(), GateContext("r"))
    assert decision.verdict is GateVerdict.DENY
    assert NO_TERMINAL in decision.reason and "denied by unavailable" in decision.reason
    assert NO_TERMINAL in out.getvalue()


def test_approver_choice_without_a_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    pick = commands._approver
    assert isinstance(
        pick(argparse.Namespace(approve="terminal", target="macos")), NoTerminalApprover
    )
    assert isinstance(
        pick(argparse.Namespace(approve="auto", target="browser")), NoTerminalApprover
    )
    assert pick(argparse.Namespace(approve="auto", target="macos")) is None
    assert pick(argparse.Namespace(approve="none", target="browser")) is None


def test_run_help_documents_approve(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--help"]) == 0
    text = " ".join(capsys.readouterr().out.split())
    for words in ("approval_timeout_s", "not a TTY", "denied at once", "preapprove"):
        assert words in text


# --- 4. bench dependency -------------------------------------------------------------------


def test_jsonschema_is_a_runtime_dependency() -> None:
    project = tomllib.loads((BRAIN / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert any(dep.startswith("jsonschema") for dep in project["dependencies"])


def test_bench_names_a_missing_dependency(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(name: str) -> Any:
        raise ModuleNotFoundError("No module named 'jsonschema'")

    monkeypatch.setattr("importlib.import_module", broken)
    assert main(["bench", "--help"]) == 2
    assert "jsonschema" in capsys.readouterr().err


# --- 5. voice help -------------------------------------------------------------------------


def test_voice_help_names_the_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["voice", "--help"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: anydive voice") and "until A-10" not in out
