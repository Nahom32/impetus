"""When a piece of legal work is delivered (once its last step is done), and
how much of it is left."""

from collections.abc import Mapping
from dataclasses import dataclass

from impetus.core.budget import Usage
from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective
from impetus.core.snapshot import Snapshot
from impetus.domains.casework.settings import kind_of, steps


@dataclass(frozen=True, slots=True)
class MatterHandled:
    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        kind = kind_of(objective)
        if kind is None:
            return None
        last = steps(kind)[-1]
        done = any(
            g.target_outcome == last and g.state is GoalState.SATISFIED
            for g in snapshot.goals_for(objective.id)
        )
        return f"the {kind} is done" if done else None


@dataclass(frozen=True, slots=True)
class WorkLeft:
    """Minutes of work an objective has left: every step not yet done, and for
    paused work what its checkpoint says remains. ``None`` until the piece is
    requested."""

    costs: Mapping[str, Usage]

    def minutes(self, objective: Objective, snapshot: Snapshot) -> float | None:
        kind = kind_of(objective)
        goals = snapshot.goals_for(objective.id)
        if kind is None or not goals:
            return None
        left = 0.0
        for name in steps(kind):
            mine = [g for g in goals if g.target_outcome == name]
            if any(g.state is GoalState.SATISFIED for g in mine):
                continue
            done = max((_progress(g) for g in mine), default=0.0)
            left += self.costs[name]["minutes"] * (1.0 - done)
        return left


def _progress(goal: Goal) -> float:
    if goal.checkpoint is None:
        return 0.0
    value = goal.checkpoint.data.get("progress")
    return float(value) if isinstance(value, int | float) else 0.0
