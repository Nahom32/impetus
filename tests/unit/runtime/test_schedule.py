from datetime import timedelta

from impetus.core.ids import GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Conclusion, ConclusionKind, WakeAt, WakeOnJob
from impetus.runtime.schedule import due, next_due, scheduled
from tests.factories import JOB, NOW, OBJ, goal, objective, snapshot

WARN = timedelta(minutes=30)
DEADLINE = NOW + timedelta(hours=1)


def test_deadlines_get_a_warning_and_an_expiry_timer() -> None:
    snap = snapshot(objectives=(objective(deadline=DEADLINE),))
    timers = scheduled(snap, WARN)
    assert [(t.name, t.fire_at, t.objective_id) for t in timers] == [
        ("deadline_near", DEADLINE - WARN, OBJ),
        ("deadline", DEADLINE, OBJ),
    ]
    assert due(snap, NOW, WARN) == []
    assert [t.name for t in due(snap, DEADLINE - WARN, WARN)] == ["deadline_near"]
    assert [t.name for t in due(snap, DEADLINE, WARN)] == ["deadline_near", "deadline"]
    assert next_due(snap, NOW, WARN) == DEADLINE - WARN
    assert next_due(snap, DEADLINE - WARN, WARN) == DEADLINE
    assert next_due(snap, DEADLINE, WARN) is None


def test_waiting_goals_wake_at_their_time() -> None:
    at = NOW + timedelta(minutes=10)
    blocked = goal("b", GoalState.BLOCKED, wake_conditions=(WakeOnJob(JOB), WakeAt(at)))
    ready = goal("r", GoalState.READY)
    [timer] = scheduled(snapshot(blocked, ready), WARN)
    assert (timer.name, timer.fire_at, timer.goal_id) == ("wake", at, GoalId("b"))


def test_concluded_objectives_and_open_ended_ones_need_no_timers() -> None:
    done = objective(
        deadline=DEADLINE, conclusion=Conclusion(kind=ConclusionKind.DELIVERED, at=NOW, note="x")
    )
    assert scheduled(snapshot(objectives=(done,)), WARN) == []
    assert scheduled(snapshot(), WARN) == []


class Left:
    def __init__(self, minutes: float | None) -> None:
        self.left = minutes

    def minutes(self, objective: object, snapshot: object) -> float | None:
        return self.left


def test_an_objective_with_remaining_work_gets_a_timer_when_it_becomes_threatened() -> None:
    snap = snapshot(objectives=(objective(deadline=NOW + timedelta(hours=3)),))
    timers = scheduled(snap, WARN, Left(105))
    assert next((t.name, t.fire_at) for t in timers) == (
        "threatened",
        NOW + timedelta(hours=3) - WARN - timedelta(minutes=105),
    )
    assert next_due(snap, NOW, WARN, Left(105)) == NOW + timedelta(minutes=45)


def test_no_threatened_timer_without_an_estimate_or_work_left() -> None:
    snap = snapshot(objectives=(objective(deadline=DEADLINE),))
    for remaining in (None, Left(None), Left(0)):
        assert [t.name for t in scheduled(snap, WARN, remaining)] == ["deadline_near", "deadline"]
