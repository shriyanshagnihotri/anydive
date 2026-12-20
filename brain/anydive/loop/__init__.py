"""The AnyDive brain loop (A-5): executor client, agent loop and ``run_task``.

``run_task(instruction, config, *, executor_url, target, budgets, assertions, ...)`` runs one task
and returns a :class:`RunOutcome` with the C-11 ``burst_gap_ms`` and ``first_action_ms``.
"""

from anydive.loop.agent import AgentLoop, Budgets, LoopTimings, RunOutcome
from anydive.loop.metrics import RunMetrics
from anydive.loop.run import DEFAULT_PLANNER, run_task

__all__ = [
    "DEFAULT_PLANNER",
    "AgentLoop",
    "Budgets",
    "LoopTimings",
    "RunMetrics",
    "RunOutcome",
    "run_task",
]
