"""A-6.9 fast planner first, Claude on doubt: handover rules, done checks, the loop wiring."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, end, frame, turn

from anydive.chain import ChainReport, ChainRunner, ChainTimings, Expect, Step
from anydive.chain.runner import StepOutcome
from anydive.config import ConfigError, load_config
from anydive.interfaces import (
    Assertion,
    CheckResult,
    ExecutorSession,
    ModelEvent,
    ModelEventKind,
    Observation,
    PlannedCommand,
    TaskState,
)
from anydive.interfaces.types import CheckVerdict
from anydive.loop import AgentLoop, Budgets, LoopTimings
from anydive.loop.agent import REPAIR_ROLE
from anydive.loop.client import ExecutorClient, ReconnectPolicy
from anydive.planner.fastfirst import FastFirstPlanner, FastPlanner
from anydive.planner.steps import StepPlanner
from anydive.proto import (
    CaptureOptions,
    CommandType,
    ImageFormat,
    ResultBody,
    ResultStatus,
    TraceEvent,
    TraceKind,
)

TASK = TaskState("r1", "Go to step 2", 1, 1)
STEPS = ("q1", "plan_steps", {"steps": [{"action": "click", "target": "Next"}]})
DONE = ("q2", "done", {"reason": "the page says saved"})
CLICK = ("c1", "left_click", {"coordinate": [100, 100]})
FINISH = ("cf", "finish", {"outcome": "done", "reason": "finished"})


def handoff() -> list[ModelEvent]:
    return [ModelEvent(ModelEventKind.TEXT, text="HANDOFF"), end([], stop_reason="end_turn")]


def make(fast: ScriptedProvider, strong: ScriptedProvider, **kw: Any) -> FastFirstPlanner:
    return FastFirstPlanner(
        FastPlanner(fast, "qwen/qwen4-35b-a3b", coords="norm1000"),
        StepPlanner(strong, "claude-sonnet-5-5", target="browser"),
        **kw,
    )


def obs(hash_: str, results: tuple[ResultBody, ...] = ()) -> Observation:
    return Observation(frames=(frame(f"f{hash_}", hash_),), results=results)


async def turn_of(p: FastFirstPlanner, o: Observation) -> list[PlannedCommand]:
    return [c async for c in p.plan(o, TASK) if c.command.state.value == "ready"]


def chain(ok: bool = True, checked: bool = False, reason: str = "expect_failed") -> ChainReport:
    step = Step("click", "Next", expect=Expect(text_visible="2") if checked else None)
    note = "checked: text '2' visible" if checked else "done"
    report = ChainReport([step], [StepOutcome(step, ok, note if ok else "expected text")])
    if not ok:
        report.reason, report.evidence = reason, "visible text: Step 1"
    return report


async def fast_steps(p: FastFirstPlanner, o: Observation, report: ChainReport) -> None:
    await turn_of(p, o)
    assert p.turn_role == "easy" and p.take_steps()
    p.chain_done(report)
    assert p.take_done() is None


def request_text(provider: ScriptedProvider, n: int = -1) -> str:
    parts: list[str] = []
    for message in provider.requests[n].messages:
        content = message.get("content")
        for block in content if isinstance(content, list) else ():
            if block.get("type") == "text":
                parts.append(str(block["text"]))
            elif block.get("type") == "tool_result":
                inner = block.get("content")
                parts.append(inner if isinstance(inner, str) else str(inner))
    return "\n".join(parts)


async def test_fast_keeps_control_while_steps_pass_and_the_screen_moves() -> None:
    fast = ScriptedProvider(turn(STEPS), turn(STEPS))
    p = make(fast, ScriptedProvider())
    await fast_steps(p, obs("a"), chain())
    await fast_steps(p, obs("b"), chain())
    assert p.handovers == [] and p.turns["fast"] == 2
    # the fast planner gets only plan_steps and done
    assert [t["name"] for t in fast.requests[0].tools] == ["plan_steps", "done"]


async def test_a_chain_break_hands_over_with_the_evidence() -> None:
    strong = ScriptedProvider(turn(CLICK))
    p = make(ScriptedProvider(turn(STEPS)), strong)
    await fast_steps(p, obs("a"), chain(ok=False, reason="not_found"))
    planned = await turn_of(p, obs("b"))
    assert p.turn_role == "planner" and p.handovers == ["chain:not_found"]
    assert [c.command.type for c in planned] == [CommandType.CLICK]
    text = request_text(strong)
    assert "faster helper" in text and "Step 1" in text and "click 'Next' -> failed" in text


async def test_a_failed_check_after_a_screen_change_gets_one_replan() -> None:
    fast = ScriptedProvider(turn(STEPS), turn(STEPS))
    p = make(fast, ScriptedProvider(turn(CLICK)))
    await fast_steps(p, obs("a"), chain(ok=False))
    await fast_steps(p, obs("b"), chain(ok=False))  # the fast planner tries again, once
    assert p.replans == 1 and p.handovers == []
    assert "visible text: Step 1" in request_text(fast)  # it saw the report
    await turn_of(p, obs("c"))
    assert p.handovers == ["chain:expect_failed"]


async def test_a_failed_check_without_a_screen_change_hands_over() -> None:
    p = make(ScriptedProvider(turn(STEPS)), ScriptedProvider(turn(CLICK)))
    await fast_steps(p, obs("a"), chain(ok=False))
    await turn_of(p, obs("a"))
    assert p.replans == 0 and p.handovers == ["chain:expect_failed"]


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        (handoff(), "refused"),
        (turn(("q1", "plan_steps", {"steps": [{"action": "drag"}]})), "invalid"),
        (turn(("q1", "left_click", {"coordinate": [1, 1]})), "invalid"),
    ],
)
async def test_no_usable_plan_hands_over(script: list[ModelEvent], reason: str) -> None:
    p = make(ScriptedProvider(script), ScriptedProvider(turn(CLICK)))
    await turn_of(p, obs("a"))
    assert p.take_steps() == [] and p.take_done() is None
    await turn_of(p, obs("b"))
    assert p.handovers == [reason]


async def test_no_screen_change_hands_over() -> None:
    p = make(ScriptedProvider(turn(STEPS)), ScriptedProvider(turn(CLICK)))
    await fast_steps(p, obs("a"), chain())
    await turn_of(p, obs("a"))
    assert p.handovers == ["no_change"]


async def test_turns_without_a_new_screen_stall() -> None:
    p = make(ScriptedProvider(turn(STEPS), turn(STEPS), turn(STEPS)), ScriptedProvider(turn(CLICK)))
    await fast_steps(p, obs("a"), chain())
    await fast_steps(p, obs("b"), chain())  # back to a: seen before
    await fast_steps(p, obs("a"), chain())
    await turn_of(p, obs("b"))
    assert p.handovers == ["stalled"]


async def test_checked_steps_count_as_progress() -> None:
    p = make(ScriptedProvider(turn(STEPS), turn(STEPS), turn(STEPS)), ScriptedProvider())
    await fast_steps(p, obs("a"), chain(checked=True))
    await fast_steps(p, obs("b"), chain(checked=True))
    await fast_steps(p, obs("a"), chain(checked=True))
    assert p.handovers == []


async def test_done_that_passes_its_checks_finishes_without_a_model_call() -> None:
    fast = ScriptedProvider(turn(DONE))
    p = make(fast, ScriptedProvider())
    await turn_of(p, obs("a"))
    assert p.take_steps() == []
    assert p.take_done() == "the page says saved"
    p.done_checked(True)
    planned = await turn_of(p, obs("a"))
    assert len(fast.requests) == 1
    assert [c.command.type for c in planned] == [CommandType.STOP]
    assert planned[0].command.args == {"outcome": "done", "reason": "the page says saved"}


@pytest.mark.parametrize(
    ("passed", "reason", "said"),
    [(False, "repair", "text_visible fail"), (None, "confirm_done", "finish")],
)
async def test_done_without_passing_checks_goes_to_claude(
    passed: bool | None, reason: str, said: str
) -> None:
    strong = ScriptedProvider(turn(FINISH))
    p = make(ScriptedProvider(turn(DONE)), strong)
    await turn_of(p, obs("a"))
    p.take_steps()
    assert p.take_done() is not None
    p.done_checked(passed, "text_visible fail")
    await turn_of(p, obs("a"))
    assert p.handovers == [reason]
    assert said in request_text(strong) and "page says saved" in request_text(strong)


async def test_a_retried_done_is_not_a_stall_and_claude_repairs_the_second() -> None:
    fast = ScriptedProvider(turn(DONE), turn(DONE))
    strong = ScriptedProvider(turn(FINISH))
    p = make(fast, strong)
    await turn_of(p, obs("a"))
    p.take_steps()
    assert p.take_done() is not None
    assert p.retry_done("The checks did not pass (text_visible fail).")
    await turn_of(p, obs("a"))  # same screen: no no_change handover, the fast model again
    assert p.turn_role == "easy" and p.handovers == []
    p.take_steps()
    assert p.take_done() is not None
    assert not p.retry_done("still failing")  # once per run
    p.repair("still failing")
    await turn_of(p, obs("a"))
    assert p.handovers == ["repair"] and p.turn_role == "planner"


async def test_claude_dones_are_never_given_to_the_fast_model() -> None:
    p = make(ScriptedProvider(handoff()), ScriptedProvider(turn(CLICK)))
    await turn_of(p, obs("a"))
    p.take_steps()
    await turn_of(p, obs("b"))  # Claude now
    assert not p.retry_done("checks failed")


def ok(cid: str) -> ResultBody:
    return ResultBody(id=cid, status=ResultStatus.SUCCEEDED, held_modifiers=[])


async def test_after_a_clean_claude_turn_control_returns_or_stays() -> None:
    for back in (True, False):
        fast = ScriptedProvider(handoff(), turn(STEPS))
        strong = ScriptedProvider(turn(CLICK), turn(CLICK))
        p = make(fast, strong, return_after_clean=back)
        await turn_of(p, obs("a"))
        p.take_steps()
        planned = await turn_of(p, obs("b"))  # Claude
        p.take_steps()
        await turn_of(p, obs("c", tuple(ok(c.command.id) for c in planned)))
        assert p.turn_role == ("easy" if back else "planner")
        assert p.turns["fast"] == (2 if back else 1)


async def test_claude_keeps_control_after_max_handovers() -> None:
    fast = ScriptedProvider(handoff())
    strong = ScriptedProvider(turn(CLICK), turn(CLICK))
    p = make(fast, strong, max_handovers=1)
    await turn_of(p, obs("a"))
    p.take_steps()
    planned = await turn_of(p, obs("b"))  # Claude, after the first handover
    p.take_steps()
    await turn_of(p, obs("c", tuple(ok(c.command.id) for c in planned)))  # clean, but capped
    assert p.handovers == ["refused"] and p.turn_role == "planner"
    assert p.turns == {"fast": 1, "strong": 2, "finish": 0}


# --- the loop ---------------------------------------------------------------------------------

CAPTURE = CaptureOptions(max_fps=10, max_width=1280, format=ImageFormat.PNG)
FAST = LoopTimings(settle_s=0.1, first_frame_s=5, result_s=5, takeover_quiet_s=0.3)


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-fastfirst"))


class Sink:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def write(self, event: TraceEvent) -> None:
        self.events.append(event)

    def kinds(self, kind: TraceKind) -> list[dict[str, Any]]:
        return [e.row for e in self.events if e.kind is kind]


class CountingOracle:
    """Answers ``verdicts`` in turn, then the last one again."""

    def __init__(self, *verdicts: CheckVerdict) -> None:
        self.verdicts, self.calls = verdicts, 0

    async def check(self, assertion: Assertion, session: ExecutorSession) -> CheckResult:
        self.calls += 1
        verdict = self.verdicts[min(self.calls, len(self.verdicts)) - 1]
        return CheckResult(verdict, "checked")


async def drive(url: str, p: FastFirstPlanner, oracle: CountingOracle, sink: Sink) -> Any:
    loop = AgentLoop(
        p,
        lambda: ExecutorClient(url, CAPTURE),
        trace=sink,
        oracle=oracle,
        budgets=Budgets(max_steps=6, max_minutes=1),
        timings=FAST,
        reconnect=ReconnectPolicy(attempts=3, base_delay_s=0.05),
        chain=ChainRunner(timings=ChainTimings(check_s=0.2, poll_s=0.02, react_s=0.0)),
    )
    assertions = (Assertion("text_visible", {"text": "saved"}),)
    return await asyncio.wait_for(loop.run("Save it", assertions=assertions), 30)


async def test_loop_checks_a_done_proposal_and_reuses_the_checks(
    mock_bin: Path, tmp_path: Path
) -> None:
    fast, strong = ScriptedProvider(turn(DONE)), ScriptedProvider()
    oracle, sink = CountingOracle(CheckVerdict.PASS), Sink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await drive(url, make(fast, strong), oracle, sink)
    assert outcome.success and outcome.verified
    assert oracle.calls == 1 and not strong.requests
    roles = [r["role"] for r in sink.kinds(TraceKind.MODEL_CALL)]
    assert roles == ["easy"]


async def test_loop_gives_up_after_max_repairs(mock_bin: Path, tmp_path: Path) -> None:
    fast = ScriptedProvider(turn(DONE), turn(DONE))  # its first failed done is retried
    strong = ScriptedProvider(turn(FINISH), turn(FINISH))
    oracle, sink = CountingOracle(CheckVerdict.FAIL), Sink()
    p = make(fast, strong)
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await drive(url, p, oracle, sink)
    assert not outcome.success
    assert outcome.reason == "verification failed after 2 repairs"
    assert outcome.repairs == 2 and p.repairing and p.done_retried == 1
    assert p.handovers == ["repair"] and oracle.calls == 4
    roles = [r["role"] for r in sink.kinds(TraceKind.MODEL_CALL)]
    assert roles == ["easy", "easy", REPAIR_ROLE, REPAIR_ROLE]
    assert len({r["check_id"] for r in sink.kinds(TraceKind.CHECK)}) == 4
    # Claude got the failing check as evidence, at the handover and after its own done
    assert "text_visible" in request_text(strong, 0)
    assert "checks of the end state did not pass" in request_text(strong, 1)


async def test_loop_repair_rescues_a_failed_done(mock_bin: Path, tmp_path: Path) -> None:
    fast, strong = ScriptedProvider(turn(DONE), turn(DONE)), ScriptedProvider(turn(FINISH))
    verdicts = (CheckVerdict.FAIL, CheckVerdict.FAIL, CheckVerdict.PASS)
    oracle, sink = CountingOracle(*verdicts), Sink()
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await drive(url, make(fast, strong), oracle, sink)
    assert outcome.success and outcome.verified and outcome.repairs == 1
    assert oracle.calls == 3  # the end reuses the passing checks


async def test_loop_gives_a_failed_fast_done_back_to_the_fast_planner_once(
    mock_bin: Path, tmp_path: Path
) -> None:
    """G-2 follow-up: a fast done on a screen that needs one more step (banner, overlay, slow
    load, expired session) went to Claude for the rest of the run. Now the fast model gets
    the failed checks and one more go; it does not count as a repair."""
    fast, strong = ScriptedProvider(turn(DONE), turn(DONE)), ScriptedProvider()
    oracle, sink = CountingOracle(CheckVerdict.FAIL, CheckVerdict.PASS), Sink()
    p = make(fast, strong)
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await drive(url, p, oracle, sink)
    assert outcome.success and outcome.verified and outcome.repairs == 0
    assert not strong.requests and p.handovers == [] and p.done_retried == 1
    roles = [r["role"] for r in sink.kinds(TraceKind.MODEL_CALL)]
    assert roles == ["easy", "easy"]
    assert "Your done was not accepted" in request_text(fast, 1)
    assert "text_visible" in request_text(fast, 1)


def test_fast_planner_config(tmp_path: Path) -> None:
    (tmp_path / "anydive.toml").write_text(
        '[loop]\nfast_planner = "openrouter:qwen/qwen4-35b-a3b"\n'
    )
    env = {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "sk-ant-test-0000"}
    assert load_config(env).loop.fast_planner is None
    ref = load_config({**env, "OPENROUTER_API_KEY": "or"}).loop.fast_planner
    assert ref is not None and str(ref) == "openrouter:qwen/qwen4-35b-a3b"


def test_a_call_written_as_text_is_recovered() -> None:
    from anydive.planner.fastfirst import _written_call

    steps = _written_call('plan_steps({"steps": [{"action": "click", "target": "Next"}]})')
    assert isinstance(steps, list) and steps[0].target == "Next"
    listed = _written_call('I will call plan_steps [{"action": "click", "target": "Save"}]')
    assert isinstance(listed, list) and listed[0].target == "Save"
    assert _written_call("done: the order is placed") == "the order is placed"
    assert _written_call("done") == "done"
    assert _written_call("HANDOFF") is None
    assert _written_call("plan_steps(oops") is None


async def test_fast_turn_written_as_text_does_not_hand_over() -> None:
    text = 'plan_steps({"steps": [{"action": "click", "target": "Next"}]})'
    said = [ModelEvent(ModelEventKind.TEXT, text=text), end([], stop_reason="end_turn")]
    p = make(ScriptedProvider(said), ScriptedProvider())
    await turn_of(p, obs("a"))
    steps = p.take_steps()
    assert [s.target for s in steps] == ["Next"] and p.recovered == 1
    assert p._reason is None


def test_fast_planner_is_off_on_macos_unless_listed(tmp_path: Path) -> None:
    # macOS G-1 data: Claude finishes textedit-hello-save in one burst; the fast planner's
    # steps rarely ground there, so it only added turns (A-6.11). Browser keeps it.
    env = {"ANYDIVE_HOME": str(tmp_path), "ANTHROPIC_API_KEY": "sk-ant-test-0000"}
    assert load_config(env).loop.fast_planner_targets == ("browser",)
    (tmp_path / "anydive.toml").write_text('[loop]\nfast_planner_targets = ["browser", "macos"]\n')
    assert load_config(env).loop.fast_planner_targets == ("browser", "macos")
    (tmp_path / "anydive.toml").write_text('[loop]\nfast_planner_targets = "macos"\n')
    with pytest.raises(ConfigError, match="fast_planner_targets"):
        load_config(env)


def test_the_fast_prompt_asks_to_clear_what_is_in_the_way_before_done() -> None:
    from anydive.planner.fastfirst import FAST_PROMPT

    text = " ".join(FAST_PROMPT.split())
    assert "Before done, look for what is in the way" in text
    assert "Your session expired" in text and "Sign in again" in text


# --- irreversible steps go to Claude (G-2 todo-clear-finished) -------------------------------


@pytest.mark.parametrize(
    "target",
    ["Delete", "Remove item", "Move to Trash", "Discard draft", "Clear completed", "Empty Trash"],
)
async def test_an_irreversible_fast_step_hands_over_without_running(target: str) -> None:
    steps = {"steps": [{"action": "click", "target": target, "near": "Buy milk"}]}
    strong = ScriptedProvider(turn(CLICK))
    p = make(ScriptedProvider(turn(("q1", "plan_steps", steps))), strong)
    await turn_of(p, obs("a"))
    assert p.take_steps() == []  # nothing ran
    await turn_of(p, obs("a"))
    assert p.handovers == ["irreversible"] and p.turn_role == "planner"
    sent = request_text(strong)
    assert repr(target) in sent and "cannot be undone" in sent


async def test_claude_keeps_control_after_an_irreversible_handover() -> None:
    steps = {"steps": [{"action": "click", "target": "Delete", "near": "Buy milk"}]}
    strong = ScriptedProvider(turn(CLICK), turn(CLICK))
    p = make(ScriptedProvider(turn(("q1", "plan_steps", steps))), strong)
    await turn_of(p, obs("a"))
    p.take_steps()
    planned = await turn_of(p, obs("a"))  # Claude
    p.take_steps()
    await turn_of(p, obs("b", tuple(ok(c.command.id) for c in planned)))  # clean, still Claude
    assert p.keep_strong and p.turn_role == "planner"


async def test_ordinary_steps_with_similar_words_stay_with_the_fast_planner() -> None:
    steps = {
        "steps": [
            {"action": "click", "target": "Clearance sale"},
            {"action": "click", "target": "Empty document area"},
            {"action": "type", "target": "Delete reason", "text": "duplicate"},
        ]
    }
    p = make(ScriptedProvider(turn(("q1", "plan_steps", steps))), ScriptedProvider())
    await turn_of(p, obs("a"))
    assert len(p.take_steps()) == 3 and p.handovers == []


def test_the_fast_prompt_asks_to_stop_when_the_task_is_already_done() -> None:
    from anydive.planner.fastfirst import FAST_PROMPT

    text = " ".join(FAST_PROMPT.split())
    assert "already shows the task complete" in text


def test_mac_hints_are_only_in_the_macos_fast_prompt() -> None:
    mac = FastPlanner(ScriptedProvider(), "qwen/qwen4-35b-a3b", target="macos")
    web = FastPlanner(ScriptedProvider(), "qwen/qwen4-35b-a3b", target="browser")
    assert "On the Mac" in mac._system and '"text": "cmd+b"' in mac._system
    assert "On the Mac" not in web._system and "{platform}" not in web._system
