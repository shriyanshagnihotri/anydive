"""End to end against the Go mock executor: mock driver, replay driver, regression, CLI.

Skipped when Go is not installed (CI's bench-smoke job installs it).
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from anydive_bench import regress
from anydive_bench.__main__ import main
from anydive_bench.drivers.mock import MockDriver
from anydive_bench.drivers.mock_executor import build_mock_executor
from anydive_bench.drivers.replay import ReplayDriver
from anydive_bench.fixture_server import FixtureServer
from anydive_bench.prices import load_prices
from anydive_bench.report import write_report
from anydive_bench.runner import RunPlan, run_suite
from anydive_bench.tasks import load_suite, resolve_suite
from anydive_bench.trace import read_trace

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs Go for mocks/executor")


@pytest.fixture(scope="module")
def binary(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    yield build_mock_executor(tmp_path_factory.mktemp("mock"))


async def test_smoke_suite_on_mocks(binary: Path, tmp_path: Path) -> None:
    suite = load_suite(resolve_suite("smoke"))
    with FixtureServer() as fx:
        plan = RunPlan(
            suite=suite,
            models=("mock:steady",),
            repeats=1,
            out_dir=tmp_path,
            base_url=fx.base_url,
            jobs=5,
        )
        records = await run_suite(plan, MockDriver(binary))
    assert len(records) == 5
    assert all(r.success for r in records), [(r.task_id, r.error, r.verdicts) for r in records]
    for r in records:
        trace = read_trace(tmp_path / r.trace)
        assert trace.run is not None
        assert trace.model_calls and trace.commands and trace.results and trace.frames
    report = write_report(tmp_path, load_prices())
    assert report.verdicts[0].r1 == "PASS"
    assert (tmp_path / "report.md").is_file() and (tmp_path / "report.html").is_file()


async def test_flaky_profile_fails_some_runs(binary: Path, tmp_path: Path) -> None:
    suite = load_suite(resolve_suite("smoke"))
    with FixtureServer() as fx:
        plan = RunPlan(
            suite=suite,
            models=("mock:flaky",),
            repeats=4,
            out_dir=tmp_path,
            base_url=fx.base_url,
            jobs=8,
        )
        records = await run_suite(plan, MockDriver(binary))
    assert len(records) == 20
    assert 0 < sum(r.success for r in records) < 20


async def test_replay_matches_baseline(binary: Path, tmp_path: Path) -> None:
    suite = load_suite(resolve_suite("smoke"))
    with FixtureServer() as fx:
        plan = RunPlan(
            suite=suite,
            models=("replay",),
            repeats=1,
            out_dir=tmp_path,
            base_url=fx.base_url,
            jobs=5,
        )
        records = await run_suite(plan, ReplayDriver(binary))
    current = {r.task_id: regress.summarize_run(tmp_path, r) for r in records}
    baseline = regress.load_baseline(regress.RECORDED_BASELINE)
    assert regress.compare(baseline, current) == []


def test_cli_run_and_regress(binary: Path, tmp_path: Path) -> None:
    out = tmp_path / "cli"
    assert (
        main(
            [
                "run",
                "--suite",
                "smoke",
                "--mock-executor",
                str(binary),
                "--out",
                str(out),
                "--quiet",
            ]
        )
        == 0
    )
    assert (out / "report.html").is_file()
    assert (
        main(["regress", "--mock-executor", str(binary), "--out", str(tmp_path / "reg"), "--quiet"])
        == 0
    )
    assert main(["validate", "smoke"]) == 0
