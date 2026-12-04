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
from impetus.core.records import Objective
from impetus.core.snapshot import Snapshot


@dataclass(frozen=True, slots=True)
class Verdict:
    candidate: Candidate
    cost: Usage
    """Expected cost: the larger of the motive's and the capability's estimate."""
    reasons: tuple[str, ...] = ()
    """Why it was excluded; empty if admitted."""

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
    if objective.deadline is not None and objective.deadline <= now:
        reasons.insert(0, f"objective {objective.id} passed its deadline")
    if candidate.goal is not None and not snapshot.dependencies_satisfied(candidate.goal.id):
        pending = sorted(
            d
            for d in candidate.goal.dependencies
            if snapshot.goal(d).state is not GoalState.SATISFIED
        )
        reasons.append(f"waiting on prerequisites: {', '.join(pending)}")
    if shortfall := _unaffordable(objective, cost.saturating_sub(candidate.held)):
        reasons.append(shortfall)
    return Verdict(candidate, cost, tuple(reasons))


def _unaffordable(objective: Objective, needed: Usage) -> str | None:
    budget = objective.budget
    headroom = budget.remaining
    short = [
        f"{needed[r]:g} {r} needed, {headroom[r]:g} left"
        for r in sorted(budget.limit.resources)
        if needed[r] > headroom[r] + EPSILON
    ]
    return f"over budget: {'; '.join(short)}" if short else None


def _larger(a: Usage, b: Usage) -> Usage:
    return Usage({r: max(a[r], b[r]) for r in a.resources | b.resources})
