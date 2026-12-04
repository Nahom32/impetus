"""Write rules shared by every GoalStore implementation."""

from collections.abc import Container

from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState, check_transition
from impetus.core.protocols import ConflictError, StoreError
from impetus.core.records import DispatchRequest, Goal

_IMMUTABLE_GOAL_FIELDS = ("objective_id", "target_outcome")


def check_goal_write(
    previous: Goal | None,
    goal: Goal,
    *,
    objectives: Container[ObjectiveId],
    goals: Container[GoalId],
) -> None:
    """Validate saving ``goal`` over ``previous`` (``None`` for a new goal).

    New goals must start as Candidates. Updates must keep the goal's identity
    and move along a legal lifecycle edge. Referenced objectives and dependencies
    must already exist.
    """
    if goal.objective_id not in objectives:
        raise StoreError(f"goal {goal.id} references unknown objective {goal.objective_id}")
    if missing := sorted(dep for dep in goal.dependencies if dep not in goals):
        raise StoreError(f"goal {goal.id} depends on unknown goals {missing}")
    if previous is None:
        if goal.state is not GoalState.CANDIDATE:
            raise StoreError(f"new goal {goal.id} must start as a candidate, not {goal.state}")
        return
    for name in _IMMUTABLE_GOAL_FIELDS:
        if getattr(previous, name) != getattr(goal, name):
            raise StoreError(f"goal {goal.id}: {name} cannot change")
    if previous.state is not goal.state:
        check_transition(previous.state, goal.state, goal.closure_reason)


def check_new_dispatch(
    request: DispatchRequest,
    *,
    existing: DispatchRequest | None,
    goals: Container[GoalId],
) -> None:
    if existing is not None:
        raise ConflictError(f"dispatch request {request.attempt_id} already exists")
    if request.goal_id not in goals:
        raise StoreError(f"dispatch request for unknown goal {request.goal_id}")
    if not request.is_pending:
        raise StoreError("a new dispatch request must not be marked as sent")
