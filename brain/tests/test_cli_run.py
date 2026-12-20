"""``anydive run`` and the shared runner against the real executor's fake target, with a
scripted model: live output, trace persistence, approvals and exit codes."""

from __future__ import annotations

import functools
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from a5_planner_helpers import ScriptedProvider, turn
from a8_executor import build_executor, real_executor

from anydive.cli import codes, main, runner
from anydive.cli.approval import ApprovalAnswer, ApprovalRequest
from anydive.cli.runner import RunRequest, execute
from anydive.config import load_config
from anydive.interfaces import GateContext, GateDecision, GateVerdict, PlannedCommand
from anydive.loop import Budgets
from anydive.proto import RunOutcome, TraceEvent, TraceKind
from anydive.trace import export_events

TYPE = ("t1", "type", {"text": "Ana Lima"})
DONE = ("t2", "finish", {"outcome": "done", "reason": "typed the name"})
IMPOSSIBLE = ("t1", "finish", {"outcome": "impossible", "reason": "no such form"})


@pytest.fixture(scope="module")
def executor_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_executor(tmp_path_factory.mktemp("a10-run"))


@pytest.fixture
def fake_script(tmp_path: Path) -> Path:
    path = tmp_path / "fake.json"
    path.write_text(json.dumps({"readbacks": {"text": {"text": "Order confirmed"}}}), "utf-8")
    return path


class AskGate:
    async def review(self, cmd: PlannedCommand, ctx: GateContext) -> GateDecision:
        if str(cmd.command.type) == "text":
            return GateDecision(GateVerdict.ASK, "types into a form", "submit_form")
        return GateDecision(GateVerdict.ALLOW, "fine")


class Yes:
    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer:
        return ApprovalAnswer(True, "terminal")


async def test_execute_persists_trace_streams_rows_and_records_approvals(
    executor_bin: Path, fake_script: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "load_gate", lambda path, interactive: AskGate())
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    seen: list[TraceKind] = []
    async with real_executor(
        executor_bin, "--target", "fake", "--fake-script", str(fake_script)
    ) as url:
        outcome = await execute(
            cfg,
            RunRequest(
                "Type the name",
                target="browser",
                executor_url=url,
                run_id="r-ok",
                assertions=(),
                budgets=Budgets(max_steps=5, max_minutes=1),
            ),
            listeners=[lambda e: seen.append(e.kind)],
            approver=Yes(),
            provider=ScriptedProvider(turn(TYPE), turn(DONE)),
        )
    assert outcome.outcome is RunOutcome.SUCCESS
    rows = list(export_events("r-ok", tmp_path, redact=False))
    approvals = [r.row for r in rows if r.kind is TraceKind.APPROVAL]
    assert approvals and approvals[0]["by"] == "terminal" and approvals[0]["decision"] == "allow"
    for row in rows:
        row.decode_row()  # valid C-7 rows, including the one the surface wrote
    assert TraceKind.COMMAND in seen and TraceKind.RUN in seen


@pytest.fixture
def scripted(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    turns: list[Any] = []
    real = execute

    def patched(cfg: Any, req: RunRequest, **kw: Any) -> Any:
        options: dict[str, Any] = kw | {"provider": ScriptedProvider(*turns)}
        return real(cfg, req, **options)

    monkeypatch.setattr("anydive.cli.commands.execute", functools.partial(patched))
    yield turns


@pytest.mark.parametrize(
    ("turns", "code", "says"),
    [
        ([turn(TYPE), turn(DONE)], codes.OK, "success: typed the name"),
        ([turn(IMPOSSIBLE)], codes.IMPOSSIBLE, "impossible: no such form"),
    ],
)
def test_run_command_output_and_exit_codes(
    executor_bin: Path,
    fake_script: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scripted: list[Any],
    turns: list[Any],
    code: int,
    says: str,
) -> None:
    import asyncio

    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    scripted.extend(turns)

    async def go() -> int:
        async with real_executor(
            executor_bin, "--target", "fake", "--fake-script", str(fake_script)
        ) as url:
            return await asyncio.to_thread(
                main,
                [
                    "run",
                    "Type the name",
                    "--target",
                    "browser",
                    "--executor-url",
                    url,
                    "--run-id",
                    "r-cli",
                    "--assert",
                    "text_visible:Order confirmed",
                    "--max-steps",
                    "5",
                ],
            )

    assert asyncio.run(go()) == code
    captured = capsys.readouterr()
    assert says in captured.out
    assert "Ana Lima" not in captured.out + captured.err  # typed text is never printed
    if code == codes.OK:
        assert "step   1  Typing 8 characters" in captured.err
        assert "check pass" in captured.out
        assert main(["trace", "show", "r-cli", "--json"]) == codes.OK
        shown = json.loads(capsys.readouterr().out)
        assert shown["outcome"] == "success" and shown["checks"][0]["verdict"] == "pass"
        assert main(["trace", "export", "last", "-o", str(tmp_path / "out.jsonl")]) == 0
        exported = (tmp_path / "out.jsonl").read_text()
        assert "Ana Lima" not in exported  # typed text is redacted to its length
        events = [TraceEvent.model_validate(json.loads(x)) for x in exported.splitlines()]
        assert {e.kind for e in events} >= {TraceKind.RUN, TraceKind.COMMAND, TraceKind.CHECK}
        assert main(["trace", "export", "r-c", "--html", "-o", str(tmp_path / "r.html")]) == 0
        assert "<html" in (tmp_path / "r.html").read_text().lower()
        capsys.readouterr()
        assert main(["trace", "list", "--json"]) == codes.OK
        assert json.loads(capsys.readouterr().out)[0]["run_id"] == "r-cli"
        assert main(["trace", "show", "last"]) == codes.OK
        assert "outcome  success" in capsys.readouterr().out
        assert main(["trace", "show", "nope"]) == codes.USAGE


async def test_execute_record_keeps_live_rows_and_stores_frames(
    executor_bin: Path, fake_script: Path, tmp_path: Path
) -> None:
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    seen: list[TraceKind] = []
    async with real_executor(
        executor_bin, "--target", "fake", "--fake-script", str(fake_script)
    ) as url:
        outcome = await execute(
            cfg,
            RunRequest(
                "Type the name",
                target="browser",
                executor_url=url,
                run_id="r-rec",
                record=True,
                budgets=Budgets(max_steps=5, max_minutes=1),
            ),
            listeners=[lambda e: seen.append(e.kind)],
            provider=ScriptedProvider(turn(TYPE), turn(DONE)),
        )
    assert outcome.outcome is RunOutcome.SUCCESS
    assert TraceKind.COMMAND in seen  # live output still flows with --record (A-8 follow-up)
    run_dir = tmp_path / "runs" / "r-rec"
    assert (run_dir / "trace.db").is_file()
    frames = [e.row for e in export_events("r-rec", tmp_path) if e.kind is TraceKind.FRAME]
    stored = [f["stored_path"] for f in frames if f.get("stored_path")]
    assert stored and all((run_dir / p).is_file() for p in stored)


class No:
    async def approve(self, request: ApprovalRequest) -> ApprovalAnswer:
        return ApprovalAnswer(False, "terminal")


async def test_a_terminal_deny_writes_exactly_one_approval_row(
    executor_bin: Path, fake_script: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "load_gate", lambda path, interactive: AskGate())
    cfg = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    printed: list[TraceEvent] = []
    async with real_executor(
        executor_bin, "--target", "fake", "--fake-script", str(fake_script)
    ) as url:
        await execute(
            cfg,
            RunRequest(
                "Type the name",
                target="browser",
                executor_url=url,
                run_id="r-deny",
                budgets=Budgets(max_steps=5, max_minutes=1),
            ),
            listeners=[printed.append],
            approver=No(),
            provider=ScriptedProvider(turn(TYPE), turn(DONE)),
        )
    rows = [e.row for e in export_events("r-deny", tmp_path) if e.kind is TraceKind.APPROVAL]
    assert len(rows) == 1
    assert (rows[0]["decision"], rows[0]["by"]) == ("deny", "terminal")
    assert len([e for e in printed if e.kind is TraceKind.APPROVAL]) == 1
    exported = "\n".join(e.to_json() for e in export_events("r-deny", tmp_path))
    assert "Type the name" not in exported and "Ana Lima" not in exported


def test_run_command_unreachable_executor_exits_3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scripted: list[Any],
) -> None:
    from a5_mock_executor import free_port

    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    scripted.append(turn(DONE))
    url = f"ws://127.0.0.1:{free_port()}/v0/session"
    assert main(["run", "x", "--executor-url", url, "--json", "-q"]) == codes.EXECUTOR
    assert json.loads(capsys.readouterr().out)["outcome"] == "error"


def test_run_command_policy_without_engine_is_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ANYDIVE_HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr("anydive.cli.policy._loader", lambda: None)
    path = tmp_path / "policy.yaml"
    path.write_text("version: 1\n", encoding="utf-8")
    assert main(["run", "x", "--policy", str(path), "-q"]) == codes.USAGE
    assert "policy engine" in capsys.readouterr().err
