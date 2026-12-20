"""run_task writes the SQLite store under $ANYDIVE_HOME by default (A-8.1)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from a5_mock_executor import build_mock, mock_executor
from a5_planner_helpers import ScriptedProvider, turn

from anydive.config import load_config
from anydive.loop import Budgets, LoopTimings, run_task
from anydive.proto import TraceKind
from anydive.trace import export_jsonl, load_trace, read_events, show_run


@pytest.fixture(scope="session")
def mock_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_mock(tmp_path_factory.mktemp("mock-a8"))


async def test_real_runs_default_to_the_sqlite_store(mock_bin: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(
        turn(("t1", "type", {"text": "typed-secret-value"}), ("t2", "key", {"text": "Return"})),
        turn(("t3", "finish", {"outcome": "impossible", "reason": "no such app"})),
    )
    config = load_config(env={"ANYDIVE_HOME": str(tmp_path)})
    async with mock_executor(mock_bin, tmp_path) as url:
        outcome = await asyncio.wait_for(
            run_task(
                "Open the app",
                config,
                executor_url=url,
                provider=provider,
                time_limit_s=30,
                budgets=Budgets(max_steps=5),
                timings=LoopTimings(settle_s=0.1),
            ),
            30,
        )
    db = tmp_path / "runs" / outcome.run_id / "trace.db"
    assert db.is_file()
    events = list(read_events(db))
    assert {e.kind for e in events} >= {TraceKind.RUN, TraceKind.COMMAND, TraceKind.RESULT}
    for e in events:
        e.decode_row()
    trace = load_trace(outcome.run_id, tmp_path)
    assert trace.run is not None and str(trace.run.outcome) == "impossible"
    assert show_run("last", tmp_path).run_id == outcome.run_id
    assert "typed-secret-value" not in "\n".join(export_jsonl(outcome.run_id, tmp_path))
    # the store itself never held the typed text: only its length (C-7, A-6.9)
    raw = "\n".join(export_jsonl(outcome.run_id, tmp_path, redact=False))
    assert "typed-secret-value" not in raw and "text_length" in raw
