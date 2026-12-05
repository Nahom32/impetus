"""When an on-call engineer's objectives are delivered.

- A feature objective is delivered once the feature is deployed.
- An incident objective is delivered once the service is verified healthy,
  and, for a repeat outage, its root cause has been analysed.

Which kind an objective is follows from the work proposed for it.
"""

from dataclasses import dataclass

from impetus.core.lifecycle import GoalState
from impetus.core.records import Objective
from impetus.core.snapshot import Snapshot
from impetus.domains.ops.settings import DEPLOY, FEATURE_WORK, INCIDENT_WORK, ROOT_CAUSE, VERIFY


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
