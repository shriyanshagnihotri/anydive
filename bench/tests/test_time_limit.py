"""The runner's time limit is a backstop past the task's own limit (G-2: complete traces)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import yaml

from anydive_bench import runner
from anydive_bench.drivers.base import RunOutput, RunRequest
from anydive_bench.tasks import Suite, load_task_file

TASK = {
    "id": "slow-task",
    "group": "easy",
    "target": "browser",
    "instruction": "do it",
    "start_url": "{base_url}/x.html",
    "assertions": [{"kind": "text_visible", "text": "ok"}],
    "time_limit_s": 0.2,
}


class Sleeper:
    """Finishes on its own a little after the task's limit, as the live loop does."""

    name = "sleeper"

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    async def run(self, request: RunRequest) -> RunOutput:
        await asyncio.sleep(self.seconds)
        return RunOutput("aborted", detail="own budget")


async def _run(tmp_path: Path, seconds: float) -> runner.RunRecord:
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"tasks": [TASK]}), encoding="utf-8")
    [task] = load_task_file(path)
    plan = runner.RunPlan(
        suite=Suite(name="s", tasks=(task,), repeats=1),
        models=("mock:steady",),
        repeats=1,
        out_dir=tmp_path / "out",
        base_url="http://127.0.0.1:9",
    )
    return await runner.run_one(
        task, "mock:steady", 0, 0, plan, Sleeper(seconds), runner.NoExecutor()
    )


async def test_driver_that_stops_itself_just_after_the_limit_is_not_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "TIME_LIMIT_GRACE_S", 1.0)
    record = await _run(tmp_path, 0.4)
    assert record.error is None and record.outcome == "aborted"


async def test_driver_that_hangs_is_cancelled_after_the_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "TIME_LIMIT_GRACE_S", 0.2)
    record = await _run(tmp_path, 30)
    assert record.error == "time limit 0.2 s"
