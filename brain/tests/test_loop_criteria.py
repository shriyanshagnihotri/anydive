"""A-6.9 verify-and-repair at done: derived criteria, the Claude confirm, repairs, hidden arm."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.config import ConfigError, load_config
from anydive.interfaces import Assertion, CheckResult, ExecutorSession
from anydive.interfaces.types import CheckVerdict
from anydive.loop import AgentLoop, Budgets, LoopTimings
from anydive.loop.agent import REPAIR_ROLE
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.loop.criteria import ClaudeConfirm, CriteriaDeriver, parse_criteria
from anydive.planner.steps import StepPlanner
from anydive.proto import CaptureOptions, ImageFormat, TraceEvent, TraceKind

CAPTURE = CaptureOptions(max_fps=4, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.05, result_s=5.0)
FINISH = ("cf", "finish", {"outcome": "done", "reason": "finished"})
SAVED = {"kind": "text_visible", "params": {"text": "Saved"}}
FIELD = {
    "kind": "element_state",
    "params": {"role": "textbox", "name": "Email", "state": {"value": "a@b.c"}},
}


def criteria(*items: dict[str, Any]) -> list[Any]:
    return turn(("k1", "criteria", {"criteria": list(items)}))


def verdict(done: bool, reason: str = "") -> list[Any]:
    return turn(("v1", "verdict", {"done": done, "reason": reason}))


@pytest.fixture(scope="module")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-criteria"))


class Sink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def kinds(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


class Oracle:
    """Answers ``verdicts`` in turn, then the last one again."""

    def __init__(self, *verdicts: CheckVerdict) -> None:
        self.verdicts, self.calls = verdicts, 0

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        self.calls += 1
        return CheckResult(self.verdicts[min(self.calls, len(self.verdicts)) - 1], "looked")


async def drive(url: str, planner: ScriptedProvider, oracle: Oracle, **kw: Any) -> Any:
    sink = Sink()
    assertions = kw.pop("assertions", ())
    loop = AgentLoop(
        StepPlanner(planner, "claude-sonnet-5-5", target="browser"),
        lambda: ExecutorClient(url, CAPTURE),
        trace=sink,
        oracle=oracle,
        budgets=Budgets(max_steps=8, max_minutes=1),
        timings=FAST,
        reconnect=ReconnectPolicy(attempts=3, base_delay_s=0.05),
        **kw,
    )
    outcome = await asyncio.wait_for(loop.run("Save the email", assertions=assertions), 30)
    return outcome, sink


# --- parsing and the two Claude calls ---------------------------------------------------------


def test_parse_criteria_keeps_usable_checks_of_known_kinds() -> None:
    raw = [
        SAVED,
        FIELD,
        {"kind": "text_visible", "params": {"text": " "}},  # empty
        {"kind": "element_state", "params": {"state": {"value": "x"}}},  # no role or name
        {"kind": "screenshot_matches", "params": {"text": "x"}},  # not a derived kind
        {"kind": "url_is", "params": {"url": "https://x.test/done"}},
        {"kind": "file_exists", "params": {"path": "~/Reports/out.csv"}},
    ]
    got = parse_criteria({"criteria": raw})
    assert [a.kind for a in got] == ["text_visible", "element_state", "url_is"]  # capped at 3
    assert parse_criteria({"criteria": '[{"kind": "text_visible", "params": {"text": "a"}}]'})
    assert parse_criteria({"criteria": "not json"}) == []
    assert parse_criteria({}) == []


async def test_deriver_and_confirm_record_their_calls() -> None:
    provider = ScriptedProvider(criteria(SAVED), verdict(False, "no confirmation shown"), [])
    deriver = CriteriaDeriver(provider, "claude-sonnet-5-5", "anthropic")
    got = await deriver.derive("Save it")
    assert got == [Assertion("text_visible", {"text": "Saved"})]
    assert provider.requests[0].tools[0]["name"] == "criteria"
    assert "Save it" in str(provider.requests[0].messages)
    calls = deriver.drain_model_calls()
    assert len(calls) == 1 and calls[0].error is None and calls[0].provider == "anthropic"
    confirm = ClaudeConfirm(provider, "claude-sonnet-5-5", "anthropic")
    assert await confirm.confirm("Save it", None, ["text_visible unknown"]) == (
        False,
        "no confirmation shown",
    )
    assert "text_visible unknown" in str(provider.requests[1].messages)
    assert await confirm.confirm("Save it", None, []) == (False, "no verdict")


# --- the loop ---------------------------------------------------------------------------------


async def test_derived_criteria_that_pass_finish_the_run(mock_bin: Path, tmp_path: Path) -> None:
    checks = ScriptedProvider(criteria(SAVED, FIELD))
    oracle = Oracle(CheckVerdict.PASS)
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, sink = await drive(
            url,
            ScriptedProvider(turn(FINISH)),
            oracle,
            deriver=CriteriaDeriver(checks, "claude-sonnet-5-5", "anthropic"),
            confirm=ClaudeConfirm(checks, "claude-sonnet-5-5", "anthropic"),
        )
    assert outcome.success and outcome.repairs == 0
    assert [a.kind for a in outcome.derived] == ["text_visible", "element_state"]
    rows = sink.kinds(TraceKind.CHECK)
    assert len(rows) == 2 and all(r["check_id"].endswith("d") for r in rows)
    roles = [r["role"] for r in sink.kinds(TraceKind.MODEL_CALL)]
    assert roles.count("judge") == 1  # the derive call; no confirm needed


async def test_unsettled_derived_criteria_go_to_one_claude_confirm(
    mock_bin: Path, tmp_path: Path
) -> None:
    checks = ScriptedProvider(criteria(SAVED), verdict(True, "the form shows Saved"))
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, sink = await drive(
            url,
            ScriptedProvider(turn(FINISH)),
            Oracle(CheckVerdict.UNKNOWN),
            deriver=CriteriaDeriver(checks, "claude-sonnet-5-5", "anthropic"),
            confirm=ClaudeConfirm(checks, "claude-sonnet-5-5", "anthropic"),
        )
    assert outcome.success and outcome.repairs == 0
    assert "text_visible" in str(checks.requests[1].messages)  # the evidence
    ids = [r["call_id"] for r in sink.kinds(TraceKind.MODEL_CALL)]
    assert any("-d" in i for i in ids) and any("-c" in i for i in ids)


async def test_a_rejected_done_is_repaired_by_claude(mock_bin: Path, tmp_path: Path) -> None:
    checks = ScriptedProvider(verdict(False, "nothing was saved"), verdict(True, "saved"))
    planner = ScriptedProvider(turn(FINISH), turn(FINISH))
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, sink = await drive(
            url,
            planner,
            Oracle(CheckVerdict.PASS),
            confirm=ClaudeConfirm(checks, "claude-sonnet-5-5", "anthropic"),
        )
    assert outcome.success and outcome.repairs == 1
    assert "nothing was saved" in str(planner.requests[1].messages)
    planner_roles = [r["role"] for r in sink.kinds(TraceKind.MODEL_CALL) if r["role"] != "judge"]
    assert planner_roles == ["planner", REPAIR_ROLE]


async def test_supplied_assertions_get_repairs_then_fail(mock_bin: Path, tmp_path: Path) -> None:
    planner = ScriptedProvider(turn(FINISH), turn(FINISH))
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, _ = await drive(
            url,
            planner,
            Oracle(CheckVerdict.FAIL),
            assertions=(Assertion("text_visible", {"text": "Saved"}),),
            max_repairs=1,
        )
    assert not outcome.success and outcome.repairs == 1
    assert outcome.reason == "verification failed after 1 repairs"
    assert "text_visible" in str(planner.requests[1].messages)


async def test_hidden_assertions_are_only_checked_for_scoring(
    mock_bin: Path, tmp_path: Path
) -> None:
    oracle = Oracle(CheckVerdict.FAIL)
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome, sink = await drive(
            url,
            ScriptedProvider(turn(FINISH)),
            oracle,
            score_assertions=(Assertion("text_visible", {"text": "Saved"}),),
        )
    assert outcome.success and not outcome.verified  # the loop never saw them
    assert oracle.calls == 1 and len(sink.kinds(TraceKind.CHECK)) == 1


def test_verify_config(tmp_path: Path) -> None:
    assert load_config(env={"ANYDIVE_HOME": str(tmp_path)}).loop.max_repairs == 2
    (tmp_path / "anydive.toml").write_text("[loop]\nmax_repairs = 0\nderive_checks = false\n")
    loop = load_config(env={"ANYDIVE_HOME": str(tmp_path)}).loop
    assert loop.max_repairs == 0 and not loop.derive_checks
    (tmp_path / "anydive.toml").write_text("[loop]\nmax_repairs = -1\n")
    with pytest.raises(ConfigError):
        load_config(env={"ANYDIVE_HOME": str(tmp_path)})
