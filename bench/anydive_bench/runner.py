"""Runner (A-9.3): tasks x models x repeats, in parallel, one C-7 trace per run.

Output directory layout::

    <out>/meta.json              suite, driver, models, repeats, times
    <out>/results.jsonl          one RunRecord per run
    <out>/runs/<run_id>/trace.jsonl
    <out>/report.md, report.html (written by the report step)
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import re
import shlex
import time
import zlib
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from anydive_bench.drivers.base import AgentDriver, RunOutput, RunRequest
from anydive_bench.drivers.mock_executor import free_port, wait_for_port
from anydive_bench.metrics import canonical_assertion, checks_by_assertion
from anydive_bench.steps import LOCAL_KINDS, StepError, Verdict, check_local, run_step
from anydive_bench.tasks import Suite, Task, expand
from anydive_bench.trace import TraceError, read_trace

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class RunRecord:
    """What the runner stores per run. Metrics are computed from the trace at report time."""

    run_id: str
    task_id: str
    group: str
    target: str
    model: str
    repeat: int
    success: bool
    outcome: str
    verdicts: tuple[Mapping[str, Any], ...]
    trace: str
    wall_ms: float
    error: str | None = None
    calibration: str | None = None

    def to_json(self) -> str:
        """One JSON line."""
        return json.dumps(dataclasses.asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, line: str) -> RunRecord:
        """Parse one JSON line."""
        raw = json.loads(line)
        raw["verdicts"] = tuple(raw.get("verdicts", ()))
        return cls(**raw)


#: Seconds past a task's ``time_limit_s`` before the runner cancels the driver (see run_one).
TIME_LIMIT_GRACE_S: float = 30.0


class ExecutorProvider(Protocol):
    """Gives each live run an executor URL for its duration."""

    def session(self, task: Task) -> contextlib.AbstractAsyncContextManager[str | None]:
        """Yield the executor URL (None when the driver starts its own)."""
        ...


class NoExecutor:
    """For drivers that start their own executor (mock, replay)."""

    @contextlib.asynccontextmanager
    async def session(self, task: Task) -> AsyncIterator[str | None]:
        """Yield None."""
        yield None


@dataclass(frozen=True, slots=True)
class FixedExecutor:
    """One already-running executor; runs must not overlap (C-1: one brain per session)."""

    url: str

    @contextlib.asynccontextmanager
    async def session(self, task: Task) -> AsyncIterator[str | None]:
        """Yield the fixed URL."""
        yield self.url


@dataclass(frozen=True, slots=True)
class CommandExecutor:
    """Start one executor per run from a command template, e.g. a browser container::

        docker run --rm -p 127.0.0.1:{port}:7878 anydive/executor-browser

    ``{port}`` is a free loopback port and ``{addr}`` is ``127.0.0.1:{port}``.
    """

    template: str
    path: str = "/v0/session"
    start_timeout_s: float = 60.0

    @contextlib.asynccontextmanager
    async def session(self, task: Task) -> AsyncIterator[str | None]:
        """Start, wait for the port, yield the URL, stop."""
        port = free_port()
        argv = [
            a.replace("{port}", str(port)).replace("{addr}", f"127.0.0.1:{port}")
            for a in shlex.split(self.template)
        ]
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            await wait_for_port(port, self.start_timeout_s)
            yield f"ws://127.0.0.1:{port}{self.path}"
        finally:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 10)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()


@dataclass(frozen=True, slots=True)
class RunPlan:
    """Everything one invocation of the runner needs."""

    suite: Suite
    models: tuple[str, ...]
    repeats: int
    out_dir: Path
    base_url: str
    jobs: int = 4
    allow_commands: bool = False
    fixture_hosts: frozenset[str] = frozenset()
    label: str = ""
    local_base_url: str | None = None
    extra_meta: Mapping[str, Any] = field(default_factory=dict)


def model_slug(model: str) -> str:
    """Model reference made safe for ids and paths."""
    return _SAFE.sub("_", model)


def run_seed(task_id: str, model: str, repeat: int) -> int:
    """Stable seed per (task, model, repeat)."""
    return zlib.crc32(f"{task_id}|{model}|{repeat}".encode())


def expand_task(
    task: Task, values: Mapping[str, str], local: Mapping[str, str] | None = None
) -> Task:
    """A copy of the task with placeholders replaced. ``local`` (default ``values``) is used for
    what the bench itself does: setup, teardown and assertions; ``values`` for what the agent
    sees. They differ when the agent's browser reaches the fixture server under another name."""
    local = local or values
    return dataclasses.replace(
        task,
        start_url=expand(task.start_url, values) if task.start_url else None,
        setup=tuple(expand(list(task.setup), local)),
        teardown=tuple(expand(list(task.teardown), local)),
        assertions=tuple(expand(list(task.assertions), local)),
        mock=expand(dict(task.mock), values) if task.mock is not None else None,
        instruction=expand(task.instruction, values),
    )


def judge(task: Task, trace_path: Path, extra_hosts: frozenset[str]) -> list[Verdict]:
    """Every assertion's verdict: local checks by the bench, screen checks from the trace."""
    try:
        trace_checks = checks_by_assertion(read_trace(trace_path)) if trace_path.exists() else {}
    except TraceError:
        trace_checks = {}
    out: list[Verdict] = []
    for a in task.assertions:
        if a["kind"] in LOCAL_KINDS:
            out.append(check_local(a, extra_hosts))
            continue
        verdict = trace_checks.get(canonical_assertion(a))
        if verdict is None:
            out.append(Verdict(a, "fail", "trace", "no check row in trace"))
        else:
            out.append(Verdict(a, "pass" if verdict == "pass" else "fail", "trace", verdict))
    return out


async def run_one(
    task: Task,
    model: str,
    repeat: int,
    index: int,
    plan: RunPlan,
    driver: AgentDriver,
    executors: ExecutorProvider,
) -> RunRecord:
    """Setup, drive, judge, teardown for one run."""
    run_id = f"r{index:04d}-{task.id}-{model_slug(model)}-{repeat:02d}"[:64]
    run_dir = plan.out_dir / "runs" / run_id
    tmp, work = run_dir / "tmp", run_dir / "work"
    tmp.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    values = {"tmp": str(tmp), "base_url": plan.base_url, "run_id": run_id}
    local = {**values, "base_url": plan.local_base_url or plan.base_url}
    t = expand_task(task, values, local)
    trace_path = run_dir / "trace.jsonl"
    started = time.monotonic()
    error: str | None = None
    output = RunOutput("error")
    try:
        for step in t.setup:
            await run_step(step, allow_commands=plan.allow_commands, extra_hosts=plan.fixture_hosts)
        async with executors.session(t) as url:
            req = RunRequest(
                task=t,
                model=model,
                run_id=run_id,
                repeat=repeat,
                trace_path=trace_path,
                workdir=work,
                base_url=plan.base_url,
                executor_url=url,
                seed=run_seed(task.id, model, repeat),
                placeholders=values,
            )
            try:
                # The driver gets the time limit itself (the live loop's budget) and stops on
                # it, closing its trace; this outer limit is only a backstop, so it waits a
                # little longer. Cancelling at the same moment left traces without their last
                # run row (G-2).
                output = await asyncio.wait_for(
                    driver.run(req), t.time_limit_s + TIME_LIMIT_GRACE_S
                )
            except TimeoutError:
                output = RunOutput("aborted", error=f"time limit {t.time_limit_s:g} s")
        error = output.error
    except (StepError, OSError, RuntimeError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    verdicts = await asyncio.to_thread(judge, t, trace_path, plan.fixture_hosts)
    for step in t.teardown:
        try:
            await run_step(step, allow_commands=plan.allow_commands, extra_hosts=plan.fixture_hosts)
        except (StepError, OSError) as exc:
            error = error or f"teardown: {exc}"
    success = bool(verdicts) and all(v.verdict == "pass" for v in verdicts) and error is None
    return RunRecord(
        run_id=run_id,
        task_id=task.id,
        group=task.group,
        target=task.target,
        model=model,
        repeat=repeat,
        success=success,
        outcome=output.outcome,
        verdicts=tuple(
            {
                "assertion": dict(v.assertion),
                "verdict": v.verdict,
                "source": v.source,
                "detail": v.detail,
            }
            for v in verdicts
        ),
        trace=str(trace_path.relative_to(plan.out_dir)),
        wall_ms=round((time.monotonic() - started) * 1000, 1),
        error=error,
        calibration=task.calibration,
    )


async def run_suite(
    plan: RunPlan,
    driver: AgentDriver,
    executors: ExecutorProvider | None = None,
    progress: Callable[[RunRecord, int, int], None] | None = None,
) -> list[RunRecord]:
    """Run every task x model x repeat; returns records in a stable order."""
    executors = executors or NoExecutor()
    plan.out_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(t, m, r) for m in plan.models for t in plan.suite.tasks for r in range(plan.repeats)]
    meta = {
        "suite": plan.suite.name,
        "driver": driver.name,
        "models": list(plan.models),
        "repeats": plan.repeats,
        "tasks": [t.id for t in plan.suite.tasks],
        "started_at": datetime.now(UTC).isoformat(),
        "label": plan.label,
        **plan.extra_meta,
    }
    sem = asyncio.Semaphore(max(1, plan.jobs))
    results_path = plan.out_dir / "results.jsonl"
    results_path.write_text("", encoding="utf-8")
    lock = asyncio.Lock()
    done = 0

    async def one(i: int, task: Task, model: str, rep: int) -> RunRecord:
        nonlocal done
        async with sem:
            rec = await run_one(task, model, rep, i, plan, driver, executors)
        async with lock:
            with results_path.open("a", encoding="utf-8") as f:
                f.write(rec.to_json() + "\n")
            done += 1
            if progress:
                progress(rec, done, len(jobs))
        return rec

    records = await asyncio.gather(*(one(i, t, m, r) for i, (t, m, r) in enumerate(jobs)))
    meta["finished_at"] = datetime.now(UTC).isoformat()
    (plan.out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return list(records)


def load_records(out_dir: Path) -> list[RunRecord]:
    """Read ``results.jsonl`` from a run directory."""
    lines = (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()
    return [RunRecord.from_json(line) for line in lines if line.strip()]


def summary_line(records: Sequence[RunRecord]) -> str:
    """``passed/total`` for a console line."""
    return f"{sum(r.success for r in records)}/{len(records)} runs passed"
