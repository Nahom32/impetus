from datetime import timedelta
from typing import Any

import pytest

from impetus.core.ids import AttemptId, EventId, GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState, IllegalTransitionError
from impetus.core.records import (
    Event,
    EventKind,
    Goal,
    Outcome,
    OutcomeStatus,
    WakeAt,
    WakeCondition,
    WakeOnEvent,
    WakeOnGoal,
    WakeOnJob,
)
from impetus.events.identity import provenance
from impetus.events.wake import is_met, wake
from tests.factories import JOB, NOW, OBJ, goal

BLOCKED = goal("waiting", GoalState.BLOCKED)


def event(kind: EventKind = EventKind.OBSERVATION, **overrides: Any) -> Event:
    fields: dict[str, Any] = {
        "id": EventId("evt_1"),
        "kind": kind,
        "occurred_at": NOW,
        "provenance": provenance("test", NOW),
    }
    return Event(**(fields | overrides))


def outcome(status: OutcomeStatus, job_id: JobId | None = JOB) -> Event:
    return event(
        EventKind.OUTCOME,
        outcome=Outcome(
            goal_id=GoalId("other"),
            attempt_id=AttemptId("other/attempt-1"),
            status=status,
            job_id=job_id,
        ),
    )


def met(
    condition: WakeCondition,
    trigger: Event,
    before: dict[GoalId, Goal] | None = None,
    after: dict[GoalId, Goal] | None = None,
) -> bool:
    return is_met(condition, BLOCKED, trigger, before=before or {}, after=after or {})


@pytest.mark.parametrize(
    ("trigger", "expected"),
    [
        (outcome(OutcomeStatus.SUCCEEDED), True),
        (outcome(OutcomeStatus.FAILED), True),
        (outcome(OutcomeStatus.CANCELLED), True),
        (outcome(OutcomeStatus.PROGRESS), False),
        (outcome(OutcomeStatus.SUCCEEDED, JobId("job_2")), False),
        (outcome(OutcomeStatus.SUCCEEDED, None), False),
        (event(), False),
    ],
)
def test_wake_on_job(trigger: Event, expected: bool) -> None:
    assert met(WakeOnJob(JOB), trigger) is expected


@pytest.mark.parametrize(
    ("at", "expected"),
    [(NOW - timedelta(seconds=1), True), (NOW, True), (NOW + timedelta(seconds=1), False)],
)
def test_wake_at_uses_arrival_time(at: Any, expected: bool) -> None:
    late_report = event(occurred_at=NOW - timedelta(hours=1))
    assert met(WakeAt(at), late_report) is expected


@pytest.mark.parametrize(
    ("trigger", "expected"),
    [
        (event(EventKind.USER_REQUEST), True),
        (event(EventKind.USER_REQUEST, goal_id=BLOCKED.id), True),
        (event(EventKind.USER_REQUEST, goal_id=GoalId("other")), False),
        (event(EventKind.USER_REQUEST, objective_id=OBJ), True),
        (event(EventKind.USER_REQUEST, objective_id=ObjectiveId("obj_other")), False),
        (event(EventKind.TIMER), False),
    ],
)
def test_wake_on_event_kind_concerning_the_goal(trigger: Event, expected: bool) -> None:
    assert met(WakeOnEvent(EventKind.USER_REQUEST), trigger) is expected


def test_wake_on_goal_state_change() -> None:
    dep = GoalId("dep")
    blocked_dep = goal("dep", GoalState.BLOCKED)
    ready_dep = goal("dep", GoalState.READY)
    assert met(WakeOnGoal(dep), event(), {dep: blocked_dep}, {dep: ready_dep})
    assert not met(WakeOnGoal(dep), event(), {dep: blocked_dep}, {dep: blocked_dep})
    assert not met(WakeOnGoal(dep), event(), {}, {})


@pytest.mark.parametrize("state", [GoalState.SATISFIED, GoalState.CLOSED])
def test_wake_on_finished_goal(state: GoalState) -> None:
    dep = goal("dep", state)
    assert met(WakeOnGoal(dep.id), event(), {dep.id: dep}, {dep.id: dep})


def test_wake_on_goal_created_by_this_event_is_not_a_change() -> None:
    dep = goal("dep", GoalState.READY)
    assert not met(WakeOnGoal(dep.id), event(), {}, {dep.id: dep})


@pytest.mark.parametrize("state", [GoalState.BLOCKED, GoalState.SUSPENDED])
def test_wake_moves_to_ready_and_keeps_checkpoint(state: GoalState) -> None:
    sleeping = goal("g", state)
    woken = wake(sleeping)
    assert woken.state is GoalState.READY
    assert woken.wake_conditions == ()
    assert woken.checkpoint == sleeping.checkpoint


def test_wake_refuses_closed_goals() -> None:
    closed = goal("g", GoalState.CLOSED, closure_reason=ClosureReason.FAILED)
    with pytest.raises(IllegalTransitionError):
        wake(closed)
