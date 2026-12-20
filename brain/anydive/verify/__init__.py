"""Verification (A-8): oracles that judge outcomes independently of the planner (D-10).

``ReadbackOracle`` implements C-6 ``Oracle`` for the C-10 assertion kinds; it is the default
oracle of ``anydive.loop.run_task``. See ADR-0012. ``JudgedOracle`` (A-6.4) wraps it and asks
a judge when a screen check is ``unknown``.
"""

from anydive.verify.judged import SCREEN_KINDS, JudgedOracle
from anydive.verify.oracle import KINDS, ReadbackOracle

__all__ = ["KINDS", "SCREEN_KINDS", "JudgedOracle", "ReadbackOracle"]
