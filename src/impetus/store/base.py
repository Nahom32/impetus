"""Write rules shared by every GoalStore implementation.

``check_goal_transition`` and ``check_new_dispatch`` are applied by every store.
The ``check_*_references`` and ``check_goal_uniqueness`` rules are applied in
Python by stores without a database, and by constraints in the SQLite schema;
either way a violating write raises ``StoreError`` immediately.
"""

from collections.abc import Container, Mapping

from impetus.core.ids import DecisionId, GoalId, ObjectiveId, SnapshotId
from impetus.core.lifecycle import OPEN_STATES, GoalState, check_transition
from impetus.core.protocols import ConflictError, StoreError
from impetus.core.records import Decision, DispatchRequest, Goal

_IMMUTABLE_GOAL_FIELDS = ("objective_id", "target_outcome")


def check_goal_transition(previous: Goal | None, goal: Goal) -> None:
    """Validate saving ``goal`` over ``previous`` (``None`` for a new goal).

    New goals must start as Candidates. Updates must keep the goal's identity
    and move along a legal lifecycle edge.
    """
    if previous is None:
        if goal.state is not GoalState.CANDIDATE:
            raise StoreError(f"new goal {goal.id} must start as a candidate, not {goal.state}")
        return
    for name in _IMMUTABLE_GOAL_FIELDS:
        if getattr(previous, name) != getattr(goal, name):
            raise StoreError(f"goal {goal.id}: {name} cannot change")
    if previous.state is not goal.state:
        check_transition(previous.state, goal.state, goal.closure_reason)


def check_goal_references(
    goal: Goal, *, objectives: Container[ObjectiveId], goals: Container[GoalId]
) -> None:
    if goal.objective_id not in objectives:
        raise StoreError(f"goal {goal.id} references unknown objective {goal.objective_id}")
    if missing := sorted(dep for dep in goal.dependencies if dep not in goals):
        raise StoreError(f"goal {goal.id} depends on unknown goals {missing}")


def check_goal_uniqueness(goal: Goal, *, goals: Mapping[GoalId, Goal]) -> None:
    """One active goal, one open goal per dedup key, one owner per job."""
    for other in goals.values():
        if other.id == goal.id:
            continue
        if goal.state is GoalState.ACTIVE and other.state is GoalState.ACTIVE:
            raise StoreError(f"cannot activate {goal.id}: {other.id} is already active")
        if (
            goal.state in OPEN_STATES
            and other.state in OPEN_STATES
            and other.dedup_key == goal.dedup_key
        ):
            raise ConflictError(f"goal {other.id} is already open for this outcome")
        if shared := goal.outstanding_jobs & other.outstanding_jobs:
            raise StoreError(f"jobs {sorted(shared)} are already outstanding on {other.id}")


def check_decision_references(
    decision: Decision,
    *,
    decisions: Container[DecisionId],
    goals: Container[GoalId],
    objectives: Container[ObjectiveId],
    snapshots: Container[SnapshotId],
) -> None:
    if decision.id in decisions:
        raise ConflictError(f"decision {decision.id} already recorded")
    if decision.goal_id is not None and decision.goal_id not in goals:
        raise StoreError(f"decision {decision.id} names unknown goal {decision.goal_id}")
    if decision.objective_id is not None and decision.objective_id not in objectives:
        raise StoreError(f"decision {decision.id} names unknown objective {decision.objective_id}")
    if decision.snapshot_id is not None and decision.snapshot_id not in snapshots:
        raise StoreError(f"decision {decision.id} cites unrecorded snapshot {decision.snapshot_id}")


def check_new_dispatch(request: DispatchRequest, *, existing: DispatchRequest | None) -> None:
    if existing is not None:
        raise ConflictError(f"dispatch request {request.attempt_id} already exists")
    if not request.is_pending:
        raise StoreError("a new dispatch request must not be marked as sent")


def check_dispatch_references(
    request: DispatchRequest, *, goals: Container[GoalId], decisions: Container[DecisionId]
) -> None:
    if request.goal_id not in goals:
        raise StoreError(f"dispatch request for unknown goal {request.goal_id}")
    if request.decision_id not in decisions:
        raise StoreError(f"dispatch request cites unknown decision {request.decision_id}")
