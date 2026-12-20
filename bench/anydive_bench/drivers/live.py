"""Live driver: runs a task through A-5's loop against a real executor (ADR-0008).

The only code in the bench that knows the loop's entry point. It expects::

    async def anydive.loop.run_task(
        instruction: str, *, executor_url: str, model: str, trace_path: Path, run_id: str,
        start_url: str | None = None, assertions: Sequence[Assertion] = (),
        time_limit_s: float, max_steps: int | None = None,
        target: str = ..., interactive: bool = ...,   # passed when the signature has them
    ) -> str | object   # a C-7 run outcome, or an object with an ``outcome`` attribute

writing the C-7 trace as JSON lines at ``trace_path`` (C-6 ``JsonLinesTraceSink``), and running
its oracles on ``assertions`` so screen checks appear as ``check`` rows. If A-5's signature
differs, adapt ``_call`` here and nothing else.
"""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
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
        kwargs: dict[str, Any] = {
            "executor_url": request.executor_url,
            "model": request.model,
            "trace_path": request.trace_path,
            "run_id": request.run_id,
            "start_url": task.start_url,
            "assertions": to_assertions(task.assertions),
            "time_limit_s": task.time_limit_s,
            "max_steps": task.max_steps,
        }
        # Optional parameters of A-5's run_task (ADR-0009): the target kind, and unattended
        # mode so a gate "ask" is a deny instead of waiting for a person.
        params = _parameters(self._entry)
        if "target" in params:
            kwargs["target"] = task.target
        if "interactive" in params:
            kwargs["interactive"] = False
        return await self._entry(task.instruction, **kwargs)


def _parameters(entry: Callable[..., Any]) -> frozenset[str]:
    try:
        return frozenset(inspect.signature(entry).parameters)
    except (TypeError, ValueError):
        return frozenset()


def to_assertions(assertions: Sequence[Mapping[str, Any]]) -> list[Any]:
    """Task assertions as the loop's ``anydive.interfaces.Assertion`` (kind + params). The loop
    writes them back as ``{"kind": ..., **params}`` in check rows, which the bench matches."""
    try:
        from anydive.interfaces import Assertion
    except ImportError:  # pragma: no cover - brain without the interfaces package
        return [dict(a) for a in assertions]
    return [Assertion(a["kind"], {k: v for k, v in a.items() if k != "kind"}) for a in assertions]
