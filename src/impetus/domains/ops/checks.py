"""When an on-call engineer's objectives are delivered.

- A feature objective is delivered once the feature is deployed.
- An incident objective is delivered once the service is verified healthy,
  and, for a repeat outage, its root cause has been analysed.

Which kind an objective is follows from the work proposed for it.
"""

from dataclasses import dataclass

from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective
from impetus.core.snapshot import Snapshot
from impetus.domains.ops.settings import (
    DEPLOY,
    FEATURE_WORK,
    INCIDENT_WORK,
    MITIGATE,
    ROOT_CAUSE,
    TRIAGE,
    VERIFY,
    Settings,
)


def is_repeat(snapshot: Snapshot, objective: Objective) -> bool:
    """Whether the alert behind an incident says the outage is a repeat."""
    return any(
        e.data.get("repeat") is True for g in snapshot.goals_for(objective.id) for e in g.evidence
    )


@dataclass(frozen=True, slots=True)
class OpsDelivered:
    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        goals = snapshot.goals_for(objective.id)
        done = {g.target_outcome for g in goals if g.state is GoalState.SATISFIED}
        outcomes = {g.target_outcome for g in goals}
        if outcomes & set(FEATURE_WORK):
            return "the feature is deployed" if DEPLOY in done else None
        if outcomes & set(INCIDENT_WORK):
            if VERIFY not in done:
                return None
            if is_repeat(snapshot, objective) and ROOT_CAUSE not in done:
                return None
            return "the service is verified healthy"
        return None


@dataclass(frozen=True, slots=True)
class OpsLeft:
    """Minutes of work an objective has left: a feature's steps not yet done,
    or an incident's (with its root-cause analysis for a repeat outage), and
    for paused work what its checkpoint says remains. ``None`` while the
    objective has no work yet (an incident before its alert)."""

    settings: Settings

    def minutes(self, objective: Objective, snapshot: Snapshot) -> float | None:
        goals = snapshot.goals_for(objective.id)
        outcomes = {g.target_outcome for g in goals}
        costs = {
            "implement the feature": self.settings.implement_cost,
            "write tests for the feature": self.settings.tests_cost,
            "request a review of the feature": self.settings.review_cost,
            "deploy the feature": self.settings.deploy_cost,
            TRIAGE: self.settings.triage_cost,
            MITIGATE: self.settings.mitigate_cost,
            VERIFY: self.settings.verify_cost,
            ROOT_CAUSE: self.settings.root_cause_cost,
        }
        if outcomes & set(FEATURE_WORK):
            plan: tuple[str, ...] = FEATURE_WORK
        elif outcomes & set(INCIDENT_WORK):
            plan = (TRIAGE, MITIGATE, VERIFY)
            if is_repeat(snapshot, objective):
                plan = (*plan, ROOT_CAUSE)
        else:
            return None
        left = 0.0
        for outcome in plan:
            mine = [g for g in goals if g.target_outcome == outcome]
            if any(g.state is GoalState.SATISFIED for g in mine):
                continue
            done = max((_progress(g) for g in mine), default=0.0)
            left += costs[outcome]["minutes"] * (1.0 - done)
        return left


def _progress(goal: Goal) -> float:
    if goal.checkpoint is None:
        return 0.0
    value = goal.checkpoint.data.get("progress")
    return float(value) if isinstance(value, int | float) else 0.0
