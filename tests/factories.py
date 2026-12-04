"""Builders for core records with sensible defaults, for use in tests."""

from datetime import UTC, datetime
from typing import Any

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    Authority,
    AuthorityKind,
    Checkpoint,
    Evidence,
    Goal,
    Objective,
    Proposal,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
OBJ = ObjectiveId("obj_compare")
JOB = JobId("job_1")
HELD = Usage(gpu_hours=3)
"""The allowance ``seed`` gives goals that pass through Active."""


def evidence(claim: str = "two runs finished", **overrides: Any) -> Evidence:
    fields: dict[str, Any] = {"source": "executor", "claim": claim, "observed_at": NOW}
    return Evidence(**(fields | overrides))


def objective(**overrides: Any) -> Objective:
    fields: dict[str, Any] = {
        "id": OBJ,
        "authority": Authority(kind=AuthorityKind.USER, principal="user"),
        "desired_outcome": "compare three temporal graph explainers",
        "scope": "the three named explainers on the agreed benchmark",
        "priority": 1,
        "budget": Budget(limit=Usage(gpu_hours=10)),
        "created_at": NOW,
    }
    return Objective(**(fields | overrides))


def proposal(outcome: str = "validate finished runs", **overrides: Any) -> Proposal:
    fields: dict[str, Any] = {
        "objective_id": OBJ,
        "target_outcome": outcome,
        "proposed_by": "evidence_check",
        "evidence": (evidence(),),
        "success_check": "validation report exists",
        "expected_benefit": "catch errors before the comparison",
        "required_capability": "validate",
        "estimated_cost": Usage(gpu_hours=1),
    }
    return Proposal(**(fields | overrides))


def state_requirements(goal_id: GoalId, state: GoalState) -> dict[str, Any]:
    """Field values a goal needs to be valid in ``state``."""
    match state:
        case GoalState.ACTIVE:
            return {"allowance": Allowance(goal_id=goal_id, amount=Usage(gpu_hours=1))}
        case GoalState.SUSPENDED:
            return {
                "checkpoint": Checkpoint(summary="halfway", saved_at=NOW),
                "wake_conditions": (WakeOnJob(JOB),),
            }
        case GoalState.BLOCKED:
            return {"wake_conditions": (WakeOnJob(JOB),)}
        case GoalState.CLOSED:
            return {"closure_reason": ClosureReason.CANCELLED}
        case _:
            return {}


def goal(
    goal_id: str = "goal_a",
    state: GoalState = GoalState.CANDIDATE,
    *,
    objective_id: ObjectiveId = OBJ,
    **overrides: Any,
) -> Goal:
    """A valid goal in ``state``; ``overrides`` replace any field."""
    gid = GoalId(goal_id)
    fields: dict[str, Any] = {
        "id": gid,
        "objective_id": objective_id,
        "target_outcome": f"outcome of {goal_id}",
        "success_check": "check passes",
        "required_capability": "validate",
        "estimated_cost": Usage(gpu_hours=1),
        "state": state,
    }
    return Goal(**(fields | state_requirements(gid, state) | overrides))


def held(goal_id: GoalId, amount: Usage = HELD) -> Allowance:
    return Allowance(goal_id=goal_id, amount=amount)


_PATHS = {
    GoalState.CANDIDATE: (),
    GoalState.READY: (GoalState.READY,),
    GoalState.ACTIVE: (GoalState.READY, GoalState.ACTIVE),
    GoalState.BLOCKED: (GoalState.READY, GoalState.ACTIVE, GoalState.BLOCKED),
    GoalState.SUSPENDED: (GoalState.READY, GoalState.ACTIVE, GoalState.SUSPENDED),
    GoalState.SATISFIED: (GoalState.READY, GoalState.ACTIVE, GoalState.SATISFIED),
    GoalState.CLOSED: (GoalState.READY, GoalState.ACTIVE, GoalState.CLOSED),
}


def seed(store: GoalStore, *goals: Goal, reserved: Usage = HELD, **objective_fields: Any) -> None:
    """Store the objective and ``goals`` as given, walking each up from Candidate.

    The objective's budget has ``reserved`` already reserved, which should match
    the allowances the goals hold; ``objective_fields`` override its other fields.
    """
    budget = Budget(limit=Usage(gpu_hours=10), reserved=reserved)
    with store.transaction() as uow:
        uow.save_objective(objective(**({"budget": budget} | objective_fields)))
        for target in goals:
            uow.save_goal(
                goal(
                    target.id,
                    objective_id=target.objective_id,
                    target_outcome=target.target_outcome,
                    dependencies=target.dependencies,
                )
            )
        for target in goals:
            current = uow.snapshot().goal(target.id)
            for state in _PATHS[target.state]:
                if state is target.state:
                    current = target
                else:
                    current = current.transition(state, allowance=held(target.id))
                uow.save_goal(current)


def snapshot(*goals: Goal, objectives: tuple[Objective, ...] | None = None) -> Snapshot:
    """A snapshot holding ``goals`` and, by default, the standard objective."""
    return Snapshot(
        taken_at=NOW,
        objectives=objectives if objectives is not None else (objective(),),
        goals=goals,
    )
