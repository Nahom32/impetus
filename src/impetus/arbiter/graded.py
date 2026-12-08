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

Switching, for the four cells of the comparison: every rule has the deadline
guard (``guard``: switch when waiting for the active step, counted whole,
would leave the challenger no slack) and lets a higher priority interrupt.
``Guarded`` adds the guard to impetus's own rule; ``DiscreteInformed`` is a
two-level threshold from progress and arousal; ``GradedSwitching`` is a
continuous threshold from the same information.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from impetus.arbiter.ranking import Assessed, Score, cost_share
from impetus.arbiter.selection import ContextualSwitching, SwitchContext, Switching
from impetus.arbiter.switching import Switch, SwitchingPolicy
from impetus.arbiter.urgency import Threat, Urgency, span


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


# -------------------------------------------------------------------- switching


def guard(active: Assessed, challenger: Assessed) -> str | None:
    """Why waiting for the active step would make ``challenger`` miss its
    deadline, or ``None``: its slack minus the active step's estimated duration
    (counted whole, as the switch margin counts it) is negative."""
    slack = challenger.urgency.slack
    if slack is None:
        return None
    wait = active.urgency.step
    if slack - wait >= timedelta(0):
        return None
    return (
        f"switching from {active.candidate.outcome!r} to {challenger.candidate.outcome!r}:"
        f" waiting {span(wait)} would leave it {span(slack - wait)} of slack"
    )


def _higher_priority(active: Assessed, challenger: Assessed) -> Switch | None:
    a, c = active.candidate.objective.priority, challenger.candidate.objective.priority
    if c > a:
        return Switch(
            True,
            f"switching from {active.candidate.outcome!r} to {challenger.candidate.outcome!r}:"
            f" priority {c} is above {a}",
        )
    return None


def _others_of(active: Assessed, ctx: SwitchContext) -> list[Assessed]:
    """The round's candidates for objectives other than the active goal's."""
    mine = active.candidate.objective.id
    return [a for a in ctx.others if a.candidate.objective.id != mine]


@dataclass(frozen=True, slots=True)
class Guarded:
    """``inner`` with the deadline guard: switch whenever waiting would leave the
    challenger no slack, and otherwise ask ``inner``."""

    inner: Switching

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        why = guard(active, challenger)
        return Switch(True, why) if why else self.inner.decide(active, challenger)

    def decide_in(self, active: Assessed, challenger: Assessed, ctx: SwitchContext) -> Switch:
        why = guard(active, challenger)
        if why:
            return Switch(True, why)
        if isinstance(self.inner, ContextualSwitching):
            return self.inner.decide_in(active, challenger, ctx)
        return self.inner.decide(active, challenger)


@dataclass(frozen=True, slots=True)
class DiscreteInformed:
    """The discrete form with progress and arousal: two levels of threshold.

    High (strict switching's rule: less slack interrupts only a threatened
    deadline) when the active step is at least ``progress_level`` done and no
    other objective's candidate is threatened; low (the default's rule: less
    slack alone interrupts) otherwise. With the guard; priority interrupts.
    Without a known progress the level is low.
    """

    progress_level: float = 0.5
    strict: SwitchingPolicy = field(
        default_factory=lambda: SwitchingPolicy(slack_alone_interrupts=False)
    )
    eager: SwitchingPolicy = field(
        default_factory=lambda: SwitchingPolicy(slack_alone_interrupts=True)
    )

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        return self._with(active, challenger, high=False, why="progress unknown")

    def decide_in(self, active: Assessed, challenger: Assessed, ctx: SwitchContext) -> Switch:
        threatened = [
            a.candidate.outcome
            for a in _others_of(active, ctx)
            if a.urgency.threat in (Threat.THREATENED, Threat.CRITICAL)
        ]
        far = ctx.progress is not None and ctx.progress >= self.progress_level
        high = far and not threatened
        done = "unknown" if ctx.progress is None else f"{ctx.progress:.2f}"
        why = f"progress {done}" + (f"; threatened: {', '.join(threatened)}" if threatened else "")
        return self._with(active, challenger, high=high, why=why)

    def _with(self, active: Assessed, challenger: Assessed, *, high: bool, why: str) -> Switch:
        forced = guard(active, challenger)
        if forced:
            return Switch(True, forced)
        rule = self.strict if high else self.eager
        made = rule.decide(active, challenger)
        level = "high" if high else "low"
        return Switch(made.switch, f"{made.reason} [threshold {level}: {why}]")


@dataclass(frozen=True, slots=True)
class GradedSwitching:
    """The graded form: switch if the challenger's value exceeds the active
    goal's by a threshold that rises with the active step's progress and falls
    with the other objectives' urgency (arousal),

        A = max urgency of the candidates of objectives other than the active goal's,
        theta = clip(theta_0 + theta_p * progress - theta_a * A, theta_min, theta_max),

    after priority and the guard. As declared, the challenger's own urgency counts
    toward arousal when it serves another objective. Without a known progress,
    progress counts as 0.
    """

    params: GradedParams = GradedParams()

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        return self._decide(active, challenger, progress=None, others=[])

    def decide_in(self, active: Assessed, challenger: Assessed, ctx: SwitchContext) -> Switch:
        return self._decide(
            active, challenger, progress=ctx.progress, others=_others_of(active, ctx)
        )

    def threshold(self, progress: float | None, arousal: float) -> float:
        p = self.params
        raw = p.theta_0 + p.theta_p * (progress or 0.0) - p.theta_a * arousal
        return min(p.theta_max, max(p.theta_min, raw))

    def _decide(
        self,
        active: Assessed,
        challenger: Assessed,
        *,
        progress: float | None,
        others: Sequence[Assessed],
    ) -> Switch:
        if (made := _higher_priority(active, challenger)) is not None:
            return made
        forced = guard(active, challenger)
        if forced:
            return Switch(True, forced)
        name, other = active.candidate.outcome, challenger.candidate.outcome
        if challenger.candidate.objective.priority < active.candidate.objective.priority:
            return Switch(False, f"keeping {name!r}: {other!r} has lower priority")
        arousal = max((value(a, self.params).urgency for a in others), default=0.0)
        theta = self.threshold(progress, arousal)
        lead = value(challenger, self.params).value - value(active, self.params).value
        done = "unknown" if progress is None else f"{progress:.2f}"
        terms = f"threshold {theta:.2f} (progress {done}, arousal {arousal:.2f})"
        if lead > theta:
            return Switch(
                True, f"switching from {name!r} to {other!r}: ahead by {lead:.2f} > {terms}"
            )
        return Switch(False, f"keeping {name!r}: {other!r} ahead by {lead:.2f} <= {terms}")
