"""Exit codes of the ``anydive`` command (C-10, A-10.1).

| Code | Meaning |
| --- | --- |
| 0 | Success: the task succeeded, or every doctor check passed |
| 1 | The task failed (planner gave up or an assertion failed), or a doctor check failed |
| 2 | Usage or configuration error: bad flag, bad config file, missing key, unknown run |
| 3 | The executor was unreachable or the run ended in an error |
| 4 | The task is impossible (the planner said so) |
| 5 | The run was aborted: a budget ran out, a person took over, or it was stopped |
| 130 | Interrupted with Ctrl-C |
"""

from __future__ import annotations

from typing import Final

from anydive.proto import RunOutcome

__all__ = [
    "ABORTED",
    "EXECUTOR",
    "FAILED",
    "IMPOSSIBLE",
    "INTERRUPTED",
    "OK",
    "USAGE",
    "for_outcome",
]

OK: Final = 0
FAILED: Final = 1
USAGE: Final = 2
EXECUTOR: Final = 3
IMPOSSIBLE: Final = 4
ABORTED: Final = 5
INTERRUPTED: Final = 130

_BY_OUTCOME: Final = {
    RunOutcome.SUCCESS: OK,
    RunOutcome.FAILURE: FAILED,
    RunOutcome.IMPOSSIBLE: IMPOSSIBLE,
    RunOutcome.ABORTED: ABORTED,
    RunOutcome.ERROR: EXECUTOR,
    RunOutcome.RUNNING: EXECUTOR,
}


def for_outcome(outcome: RunOutcome) -> int:
    """The exit code for a C-7 run outcome."""
    return _BY_OUTCOME[outcome]
