"""Admission: may a candidate be worked on at all?

A candidate is admitted when its objective is still in force, the capability it
needs is permitted, granted, and ready, its prerequisites are satisfied, and its
objective's budget can cover it. Every failed check is reported, so a decision
can say exactly why something was left out.
"""

from dataclasses import dataclass
from datetime import datetime

from impetus.arbiter.candidates import Candidate
from impetus.core.budget import EPSILON, Usage
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import CapabilityRegistry
from impetus.core.records import Infeasibility, Objective
from impetus.core.snapshot import Snapshot


@dataclass(frozen=True, slots=True)
class Verdict:
    candidate: Candidate
    cost: Usage
    """Expected cost: the larger of the motive's and the capability's estimate."""
    reasons: tuple[str, ...] = ()
    """Why it was excluded; empty if admitted."""
    out_of_scope: bool = False
    """Excluded because the objective or the agent can never run it here (the
    capability is not permitted, not granted, or unknown), not because of
    anything that may change, like budget or prerequisites."""

    @property
    def admitted(self) -> bool:
        return not self.reasons


def admit(
    candidate: Candidate,
    snapshot: Snapshot,
    capabilities: CapabilityRegistry,
    now: datetime,
) -> Verdict:
    objective = candidate.objective
    work = candidate.work
    feasibility = capabilities.assess(work, snapshot)
    cost = _larger(work.estimated_cost, feasibility.estimated_cost or Usage())
    if candidate.is_active:
        return Verdict(candidate, cost)  # already admitted when it was started

    reasons = [p.detail for p in feasibility.problems]
    out_of_scope = any(p.kind in _OUT_OF_SCOPE for p in feasibility.problems)
    if objective.deadline is not None and objective.deadline <= now:
        reasons.insert(0, f"objective {objective.id} passed its deadline")
    if candidate.goal is not None and not snapshot.dependencies_satisfied(candidate.goal.id):
        pending = sorted(
            d
            for d in candidate.goal.dependencies
            if snapshot.goal(d).state is not GoalState.SATISFIED
        )
        reasons.append(f"waiting on prerequisites: {', '.join(pending)}")
    kept = outstanding_reserve(objective, snapshot)
    if shortfall := _unaffordable(objective, cost.saturating_sub(candidate.held), kept):
        reasons.append(shortfall)
    return Verdict(candidate, cost, tuple(reasons), out_of_scope)


_OUT_OF_SCOPE = frozenset(
    {
        Infeasibility.NOT_PERMITTED,
        Infeasibility.PERMISSION_DENIED,
        Infeasibility.UNKNOWN_CAPABILITY,
        Infeasibility.UNKNOWN_OBJECTIVE,
    }
)


def outstanding_reserve(objective: Objective, snapshot: Snapshot) -> Usage:
    """Capacity to keep for jobs still running under ``objective``.

    A running job's goal normally holds an allowance that already covers it.
    Whatever its estimated cost exceeds that allowance (or all of it, if the
    goal holds none, e.g. a closed goal whose job is still finishing) is kept
    back before any new work is admitted, so a late bill can't overrun the
    budget.
    """
    reserve = Usage()
    for goal in snapshot.goals_for(objective.id):
        if goal.outstanding_jobs:
            held = Usage() if goal.allowance is None else goal.allowance.amount
            reserve = reserve + goal.estimated_cost.saturating_sub(held)
    return reserve


def _unaffordable(objective: Objective, needed: Usage, kept: Usage) -> str | None:
    budget = objective.budget
    headroom = budget.remaining.saturating_sub(kept)
    short = [
        f"{needed[r]:g} {r} needed, {headroom[r]:g} left"
        + (f" after keeping {kept[r]:g} for outstanding jobs" if kept[r] > EPSILON else "")
        for r in sorted(budget.limit.resources)
        if needed[r] > headroom[r] + EPSILON
    ]
    return f"over budget: {'; '.join(short)}" if short else None


def _larger(a: Usage, b: Usage) -> Usage:
    return Usage({r: max(a[r], b[r]) for r in a.resources | b.resources})
