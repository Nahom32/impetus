from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from impetus.commitment.wake import block, suspend
from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import GoalId, JobId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, WakeAt, WakeOnGoal, WakeOnJob
from tests.factories import NOW, evidence, goal, objective

G, NEW = GoalId("g"), GoalId("urgent")
HELD = Allowance(goal_id=G, amount=Usage(gpu_hours=2))
OBJ = objective(budget=Budget(limit=Usage(gpu_hours=10), reserved=Usage(gpu_hours=2)))


def active(**overrides: Any) -> Goal:
    fields: dict[str, Any] = {"allowance": HELD, "attempts": 1, "evidence": (evidence(),)}
    return goal("g", GoalState.ACTIVE, **(fields | overrides))


def test_suspend_saves_a_checkpoint_and_resumes_after_the_interruption() -> None:
    obj, suspended = suspend(OBJ, active(), interrupted_by=NEW, reason="deadline threat", at=NOW)
    assert suspended.state is GoalState.SUSPENDED
    assert suspended.checkpoint is not None
    assert suspended.checkpoint.summary == "interrupted by urgent: deadline threat"
    assert suspended.checkpoint.saved_at == NOW
    assert dict(suspended.checkpoint.data) == {
        "interrupted_by": "urgent",
        "attempts": 1,
        "evidence_seen": 1,
    }
    assert suspended.wake_conditions == (WakeOnGoal(NEW),)
    assert suspended.allowance is None
    assert obj.budget.reserved == Usage()


def test_suspended_goal_with_a_running_job_keeps_its_allowance_and_wakes_on_it() -> None:
    busy = active(outstanding_jobs=frozenset({JobId("j2"), JobId("j1")}))
    obj, suspended = suspend(OBJ, busy, interrupted_by=NEW, reason="r", at=NOW)
    assert suspended.wake_conditions == (
        WakeOnGoal(NEW),
        WakeOnJob(JobId("j1")),
        WakeOnJob(JobId("j2")),
    )
    assert suspended.allowance == HELD
    assert obj.budget.reserved == Usage(gpu_hours=2)


# ----------------------------------------------------------------------- block


def test_block_wakes_on_running_jobs_and_keeps_the_allowance() -> None:
    busy = active(outstanding_jobs=frozenset({JobId("cluster-17")}))
    obj, blocked = block(OBJ, busy)
    assert blocked.state is GoalState.BLOCKED
    assert blocked.wake_conditions == (WakeOnJob(JobId("cluster-17")),)
    assert blocked.allowance == HELD
    assert obj.budget.reserved == Usage(gpu_hours=2)


def test_block_wakes_on_pending_dependencies_and_releases_when_idle() -> None:
    obj, blocked = block(OBJ, active(), pending=[GoalId("dep_b"), GoalId("dep_a")])
    assert blocked.wake_conditions == (WakeOnGoal(GoalId("dep_a")), WakeOnGoal(GoalId("dep_b")))
    assert blocked.allowance is None
    assert obj.budget.reserved == Usage()


def test_block_also_wakes_at_the_deadline() -> None:
    due = replace(OBJ, deadline=NOW + timedelta(hours=1))
    _, blocked = block(due, active(outstanding_jobs=frozenset({JobId("j")})))
    assert blocked.wake_conditions == (WakeOnJob(JobId("j")), WakeAt(NOW + timedelta(hours=1)))


def test_block_needs_something_to_wake_it() -> None:
    with pytest.raises(ValueError, match="no running job"):
        block(OBJ, active())
