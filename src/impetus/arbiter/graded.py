"""Graded selection: continuous urgency and switching (``docs/graded-selection.md``).

Impetus's own rules are discrete: three deadline threat levels, lexicographic
ranking tiers, and a fixed switching rule per tier. This module is the graded
(OpenPsi/MetaMo-like) form, for the pre-registered comparison; it is opt-in and
changes no default.

For a candidate $c$: schedule pressure is the work judged against its deadline
over the time left, $p = W/T$ ($1$ means exactly on time), and urgency is a
sigmoid of it,

    u = 1 / (1 + exp(-k (p - p0))),   0 without a deadline;

its value, within its objective's priority (which stays a strict first tier),
is

    V = w_u * u + w_l * unlocks - w_c * cost share.

``GradedScorer`` gives ``V`` to the existing ``ScoreRanker``.
"""

import math
from dataclasses import dataclass

from impetus.arbiter.ranking import Assessed, Score, cost_share
from impetus.arbiter.urgency import Urgency


@dataclass(frozen=True, slots=True)
class GradedParams:
    """The declared parameters (``docs/graded-selection.md``); frozen there."""

    k: float = 8.0
    """Steepness of the urgency curve."""
    p0: float = 0.8
    """Pressure at which urgency is 0.5."""
    w_u: float = 1.0
    """Weight of urgency in a candidate's value."""
    w_l: float = 0.1
    """Weight per deliverable a candidate unlocks."""
    w_c: float = 0.2
    """Weight of a candidate's cost, as a share of its objective's budget."""
    theta_0: float = 0.15
    """Base switching threshold."""
    theta_p: float = 0.30
    """Extra threshold when the active step is done (progress 1)."""
    theta_a: float = 0.25
    """Threshold reduction at full arousal."""
    theta_min: float = 0.0
    theta_max: float = 0.5

    def __post_init__(self) -> None:
        if self.k <= 0:
            raise ValueError("k must be positive")
        if self.theta_min > self.theta_max:
            raise ValueError("theta_min must not exceed theta_max")


def pressure(urgency: Urgency) -> float | None:
    """Work over time left, $p = W/T$: ``None`` without a deadline, ``inf`` once
    the deadline has passed with work left, and 0 with no work."""
    if urgency.left is None or urgency.slack is None:
        return None
    work = (urgency.left - urgency.slack).total_seconds()
    left = urgency.left.total_seconds()
    if work <= 0:
        return 0.0
    if left <= 0:
        return math.inf
    return work / left


def graded_urgency(p: float | None, params: GradedParams) -> float:
    """The sigmoid of pressure: 0.5 at ``p0``, rising towards 1; 0 without a deadline."""
    if p is None:
        return 0.0
    if math.isinf(p):
        return 1.0
    return 1.0 / (1.0 + math.exp(-params.k * (p - params.p0)))


@dataclass(frozen=True, slots=True)
class Valued:
    """A candidate's value and the terms it came from."""

    value: float
    pressure: float | None
    urgency: float
    unlocks: int
    cost: float

    def describe(self) -> str:
        p = "none" if self.pressure is None else f"{self.pressure:.2f}"
        return (
            f"value {self.value:.2f}: urgency {self.urgency:.2f} (pressure {p}),"
            f" {self.unlocks} unlocked, cost share {self.cost:.2f}"
        )


def value(assessed: Assessed, params: GradedParams) -> Valued:
    """$V(c) = w_u u(c) + w_l \\, unlocks(c) - w_c \\, cost(c)$, with its terms."""
    candidate = assessed.candidate
    p = pressure(assessed.urgency)
    u = graded_urgency(p, params)
    unlocks = len(candidate.unlocks)
    cost = cost_share(assessed.cost, candidate.objective.budget)
    v = params.w_u * u + params.w_l * unlocks - params.w_c * cost
    return Valued(v, p, u, unlocks, cost)


@dataclass(frozen=True, slots=True)
class GradedScorer:
    """Scores candidates by their graded value, for ``ScoreRanker``: within an
    objective's priority, higher value ranks first."""

    params: GradedParams = GradedParams()
    name: str = "graded urgency"

    def score(self, assessed: Assessed) -> Score:
        valued = value(assessed, self.params)
        return Score(valued.value, valued.describe())
