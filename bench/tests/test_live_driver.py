"""Live driver seam (ADR-0008), exercised with a stand-in for A-5's ``run_task``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from anydive_bench.drivers.base import RunRequest
from anydive_bench.drivers.live import LiveDriver, LiveDriverUnavailable, load_entry
from anydive_bench.fixture_server import FixtureServer
from anydive_bench.runner import FixedExecutor, RunPlan, run_suite
from anydive_bench.tasks import Suite, load_suite, resolve_suite
from tests.helpers import cmd, res


class FakeLoop:
    """Records calls and writes a tiny trace, like the real loop would."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, instruction: str, **kw: Any) -> str:
        self.calls.append({"instruction": instruction, **kw})
        Path(kw["trace_path"]).write_text(cmd("c1") + "\n" + res("c1", 0) + "\n")  # noqa: ASYNC240
        return "success"


def _task_suite() -> Suite:
    smoke = load_suite(resolve_suite("smoke"))
    return Suite(name="one", tasks=tuple(t for t in smoke.tasks if t.id == "todo-add-item"))


async def test_live_driver_passes_the_documented_arguments(tmp_path: Path) -> None:
    loop = FakeLoop()
    with FixtureServer() as fx:
        plan = RunPlan(
            suite=_task_suite(),
            models=("anthropic:claude-sonnet-5-5",),
            repeats=2,
            out_dir=tmp_path,
            base_url=fx.base_url,
            jobs=1,
        )
        records = await run_suite(
            plan, LiveDriver(loop), FixedExecutor("ws://127.0.0.1:7878/v0/session")
        )
    assert [r.outcome for r in records] == ["success", "success"]
    assert len(loop.calls) == 2
    call = loop.calls[0]
    assert call["executor_url"] == "ws://127.0.0.1:7878/v0/session"
    assert call["model"] == "anthropic:claude-sonnet-5-5"
    assert call["start_url"].startswith(f"{fx.base_url}/todo.html?run=")
    assert call["run_id"] in call["start_url"]
    assert set(call) >= {"trace_path", "assertions", "time_limit_s", "max_steps"}
    assert "target" not in call  # the stand-in has **kw only: optional names are not guessed
    first = call["assertions"][0]
    assert first.kind == "http_json" and first.params["pointer"] == "/todos/0/text"
    # the stand-in loop saved nothing, so the bench's own http_json check fails the run
    assert not records[0].success
    assert records[0].error is None


async def test_live_driver_reports_loop_errors(tmp_path: Path) -> None:
    async def broken(instruction: str, **kw: Any) -> str:
        raise RuntimeError("executor went away")

    task = _task_suite().tasks[0]
    req = RunRequest(
        task=task,
        model="m",
        run_id="r1",
        repeat=0,
        trace_path=tmp_path / "t",
        workdir=tmp_path,
        base_url="",
        executor_url="ws://127.0.0.1:1/v0/session",
    )
    out = await LiveDriver(broken).run(req)
    assert out.outcome == "error" and out.error is not None and "went away" in out.error
    no_url = await LiveDriver(broken).run(
        RunRequest(
            task=task,
            model="m",
            run_id="r1",
            repeat=0,
            trace_path=tmp_path / "t",
            workdir=tmp_path,
            base_url="",
        )
    )
    assert no_url.outcome == "error"


async def test_optional_parameters_are_passed_when_accepted(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    async def entry(
        instruction: str,
        *,
        executor_url: str,
        model: str,
        trace_path: Path,
        run_id: str,
        start_url: str | None = None,
        assertions: Any = (),
        time_limit_s: float,
        max_steps: int | None = None,
        target: str = "macos",
        interactive: bool = True,
    ) -> str:
        seen.update(target=target, interactive=interactive)
        return "success"

    task = _task_suite().tasks[0]
    req = RunRequest(
        task=task,
        model="m",
        run_id="r1",
        repeat=0,
        trace_path=tmp_path / "t",
        workdir=tmp_path,
        base_url="",
        executor_url="ws://127.0.0.1:1/v0/session",
    )
    assert (await LiveDriver(entry).run(req)).outcome == "success"
    assert seen == {"target": "browser", "interactive": False}


def test_load_entry_explains_when_loop_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("anydive_bench.drivers.live.ENTRY_MODULE", "anydive_no_such_module")
    with pytest.raises(LiveDriverUnavailable, match="A-5"):
        load_entry()
