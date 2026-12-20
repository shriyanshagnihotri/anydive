"""Tests for ``run_task``, the loop's public entry point, against the mock executor."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.config import load_config
from anydive.loop import Budgets, LoopTimings, run_task
from anydive.proto import RunOutcome as Outcome
from anydive.proto import TraceEvent, TraceKind


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-run"))


async def test_run_task_writes_a_c7_trace_and_reports_metrics(
    mock_bin: Path, tmp_path: Path
) -> None:
    provider = ScriptedProvider(
        turn(("t1", "type", {"text": "hello"}), ("t2", "key", {"text": "Return"})),
        turn(("t3", "finish", {"outcome": "impossible", "reason": "no such app"})),
    )
    config = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    trace_path = tmp_path / "runs" / "r1" / "trace.jsonl"
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await asyncio.wait_for(
            run_task(
                "Open the app",
                config,
                executor_url=url,
                provider=provider,
                run_id="r1",
                trace_path=trace_path,
                time_limit_s=30,
                budgets=Budgets(max_steps=5),
                timings=LoopTimings(settle_s=0.1),
            ),
            30,
        )
    assert outcome.outcome is Outcome.IMPOSSIBLE
    assert outcome.reason == "no such app"
    assert outcome.run_id == "r1"
    assert outcome.first_action_ms is not None
    assert provider.requests[0].model == "claude-sonnet-5-5"
    lines = trace_path.read_text().splitlines()
    rows = [TraceEvent.model_validate(json.loads(line)) for line in lines]
    assert {r.kind for r in rows} >= {TraceKind.RUN, TraceKind.COMMAND, TraceKind.RESULT}
    for row in rows:
        row.decode_row()  # every row is a valid C-7 row


async def test_run_task_rejects_providers_without_a_key(tmp_path: Path) -> None:
    # OpenRouter models are wired since A-6.2; without OPENROUTER_API_KEY they are refused.
    config = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    with pytest.raises(ValueError, match="openrouter API key"):
        await run_task("x", config, model="openrouter:some/model")
