"""Live driver: runs a task through A-5's loop against a real executor (ADR-0008).

The only code in the bench that knows the loop's entry point. It expects::

    async def anydive.loop.run_task(
        instruction: str, *, executor_url: str, model: str, trace_path: Path, run_id: str,
        start_url: str | None = None, assertions: Sequence[Mapping[str, Any]] = (),
        time_limit_s: float, max_steps: int | None = None,
    ) -> str | object   # a C-7 run outcome, or an object with an ``outcome`` attribute

writing the C-7 trace as JSON lines at ``trace_path`` (C-6 ``JsonLinesTraceSink``), and running
its oracles on ``assertions`` so screen checks appear as ``check`` rows. If A-5's signature
differs, adapt ``_call`` here and nothing else.
"""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from anydive_bench.drivers.base import RunOutput, RunRequest

ENTRY_MODULE = "anydive.loop"
ENTRY_NAME = "run_task"


class LiveDriverUnavailable(RuntimeError):
    """A-5's loop entry point is not there yet."""


def load_entry() -> Callable[..., Awaitable[Any]]:
    """Import ``anydive.loop.run_task`` or explain what is missing."""
    try:
        module = importlib.import_module(ENTRY_MODULE)
    except ImportError:
        module = None
    entry = getattr(module, ENTRY_NAME, None)
    if entry is None or not inspect.iscoroutinefunction(entry):
        raise LiveDriverUnavailable(
            f"{ENTRY_MODULE}.{ENTRY_NAME} (async) is not available yet; the live driver needs "
            "A-5's loop (ADR-0008). Use --driver mock meanwhile."
        )
    return entry  # type: ignore[no-any-return]


class LiveDriver:
    """Calls the loop; needs a reachable executor URL for every run."""

    name = "live"

    def __init__(self, entry: Callable[..., Awaitable[Any]] | None = None) -> None:
        self._entry = entry or load_entry()

    async def run(self, request: RunRequest) -> RunOutput:
        """One live run. Errors from the loop become outcome ``error`` with the message."""
        if not request.executor_url:
            return RunOutput("error", error="live runs need an executor URL")
        try:
            result = await self._call(request)
        except Exception as exc:
            return RunOutput("error", error=f"{type(exc).__name__}: {exc}")
        outcome = getattr(result, "outcome", result)
        return RunOutput(outcome=str(outcome))

    async def _call(self, request: RunRequest) -> Any:
        task = request.task
        return await self._entry(
            task.instruction,
            executor_url=request.executor_url,
            model=request.model,
            trace_path=request.trace_path,
            run_id=request.run_id,
            start_url=task.start_url,
            assertions=list(task.assertions),
            time_limit_s=task.time_limit_s,
            max_steps=task.max_steps,
        )
