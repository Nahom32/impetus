"""Shared bookkeeping for applying changes through one unit of work."""

from dataclasses import dataclass, field

from impetus.commitment.reservations import release_if_idle
from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import UnitOfWork
from impetus.core.records import Goal, Objective


@dataclass(frozen=True, slots=True)
class Transition:
    goal_id: GoalId
    source: GoalState | None
    """None for a newly adopted goal."""
    target: GoalState


@dataclass
class Session:
    """Reads the unit of work's current state and records every transition made."""

    uow: UnitOfWork
    transitions: list[Transition] = field(default_factory=list)

    def goal(self, goal_id: GoalId) -> Goal:
        return self.uow.snapshot().goal(goal_id)

    def objective(self, objective_id: ObjectiveId) -> Objective:
        return self.uow.snapshot().objective(objective_id)

    def save(self, goal: Goal) -> Goal:
        previous = self.uow.snapshot().goals.get(goal.id)
        self.uow.save_goal(goal)
        if previous is None or previous.state is not goal.state:
            source = None if previous is None else previous.state
            self.transitions.append(Transition(goal.id, source, goal.state))
        return goal

    def save_both(self, objective: Objective, goal: Goal) -> Goal:
        self.uow.save_objective(objective)
        return self.save(goal)

    def finish(
        self, goal: Goal, state: GoalState, *, reason: ClosureReason | None = None, note: str = ""
    ) -> Goal:
        """Move a goal to Satisfied or Closed, returning its allowance if it is idle."""
        finished = goal.transition(state, closure_reason=reason, closure_note=note)
        objective, finished = release_if_idle(self.objective(goal.objective_id), finished)
        return self.save_both(objective, finished)
