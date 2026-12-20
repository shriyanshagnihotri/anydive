"""Median and spread for report cells."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Summary:
    """Median with spread: p10 and p90 (inclusive method), min, max and count."""

    n: int
    median: float
    p10: float
    p90: float
    min: float
    max: float

    def fmt(self, digits: int = 0) -> str:
        """``median (p10-p90, n)`` for tables."""
        f = f"{{:.{digits}f}}"
        return f"{f.format(self.median)} ({f.format(self.p10)}-{f.format(self.p90)}, n={self.n})"


def summarize(values: Sequence[float]) -> Summary | None:
    """Summary of the values, or None when there are none."""
    if not values:
        return None
    xs = sorted(float(v) for v in values)
    if len(xs) == 1:
        p10 = p90 = xs[0]
    else:
        deciles = statistics.quantiles(xs, n=10, method="inclusive")
        p10, p90 = deciles[0], deciles[-1]
    return Summary(len(xs), statistics.median(xs), p10, p90, xs[0], xs[-1])
