"""Summaries of repeated runs: a mean and how much the runs varied."""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Spread:
    n: int
    mean: float
    stdev: float
    low: float
    high: float

    def __str__(self) -> str:
        if self.n == 1:
            return f"{self.mean:g}"
        return f"{self.mean:.3g} ± {self.stdev:.2g} (n={self.n}, {self.low:g} to {self.high:g})"


def spread(values: Sequence[float]) -> Spread:
    if not values:
        raise ValueError("no values to summarise")
    stdev = statistics.stdev(values) if len(values) > 1 else 0.0
    return Spread(len(values), statistics.fmean(values), stdev, min(values), max(values))
