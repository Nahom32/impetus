"""When a piece of writing is delivered: once its last step is done."""

from dataclasses import dataclass

from impetus.core.lifecycle import GoalState
from impetus.core.records import Objective
from impetus.core.snapshot import Snapshot
from impetus.domains.editorial.settings import kind_of, steps


@dataclass(frozen=True, slots=True)
class WritingDelivered:
    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        kind = kind_of(objective)
        if kind is None:
            return None
        last = steps(kind)[-1]
        done = any(
            g.target_outcome == last and g.state is GoalState.SATISFIED
            for g in snapshot.goals_for(objective.id)
        )
        return f"the {kind} is delivered" if done else None
