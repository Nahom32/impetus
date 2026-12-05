"""Foreground work: it holds the agent's attention, and switching away pauses it."""

from impetus.commitment.manager import CommitmentManager
from impetus.commitment.session import Transition
from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, EventId, GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    DecisionAction,
    Event,
    EventKind,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeOnGoal,
)
from tests.factories import HELD, NOW, goal, held, seed
from tests.unit.commitment.helpers import chose, decision

A, B = GoalId("a"), GoalId("b")
JOB = JobId("job-a")


def manager() -> CommitmentManager:
    """Every capability in these tests is foreground work."""
    return CommitmentManager(foreground=lambda capability: True)


def working(attempts: int = 1) -> Goal:
    return goal(
        "a",
        GoalState.ACTIVE,
        allowance=held(A),
        attempts=attempts,
        outstanding_jobs=frozenset({JOB}),
    )


def report(store: GoalStore, goal_id: GoalId, attempt: int, status: OutcomeStatus) -> None:
    event = Event(
        id=EventId(f"evt_{goal_id}_{attempt}_{status}"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(goal_id=goal_id, attempt_id=attempt_id(goal_id, attempt), status=status),
    )
    with store.transaction() as uow:
        uow.record_event(event)


def test_switching_away_pauses_foreground_work_in_progress(store: GoalStore) -> None:
    seed(store, working(), goal("b", GoalState.READY), reserved=HELD)
    with store.transaction() as uow:
        result = manager().apply(
            uow, decision(DecisionAction.DISPATCH, B, chose(B), rationale="an outage")
        )
    assert result.transitions == (
        Transition(A, GoalState.ACTIVE, GoalState.SUSPENDED),
        Transition(B, GoalState.READY, GoalState.ACTIVE),
    )
    paused = store.snapshot().goal(A)
    # it resumes when the interruption is over, never because its stopped attempt finished
    assert paused.wake_conditions == (WakeOnGoal(B),)
    assert paused.checkpoint is not None
    assert paused.checkpoint.summary == "paused, interrupted by b: an outage"
    assert paused.checkpoint.data["paused_attempt"] == 1
    assert paused.allowance == held(A)  # its job's final usage is not settled yet
    [stop] = store.pending_cancels()
    assert (stop.attempt_id, stop.reason) == (AttemptId("a/attempt-1"), "paused: interrupted by b")


def test_external_work_is_blocked_on_its_job_as_before(store: GoalStore) -> None:
    seed(store, working(), goal("b", GoalState.READY), reserved=HELD)
    with store.transaction() as uow:
        CommitmentManager().apply(uow, decision(DecisionAction.DISPATCH, B, chose(B)))
    assert store.snapshot().goal(A).state is GoalState.BLOCKED
    assert store.pending_cancels() == []


def test_finished_foreground_work_is_not_paused(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.ACTIVE, allowance=held(A)), goal("b", GoalState.READY))
    with store.transaction() as uow:
        manager().apply(uow, decision(DecisionAction.DISPATCH, B, chose(B)))
    suspended = store.snapshot().goal(A)
    assert suspended.checkpoint is not None
    assert not suspended.checkpoint.summary.startswith("paused")
    assert store.pending_cancels() == []


def test_waiting_leaves_foreground_work_active(store: GoalStore) -> None:
    seed(store, working(), reserved=HELD)
    with store.transaction() as uow:
        manager().apply(uow, decision(DecisionAction.WAIT, None))
    assert store.snapshot().goal(A).state is GoalState.ACTIVE
    with store.transaction() as uow:
        CommitmentManager().apply(uow, decision(DecisionAction.WAIT, None, decision_id="dec_2"))
    assert store.snapshot().goal(A).state is GoalState.BLOCKED  # external work frees it


def test_a_paused_attempt_neither_passes_nor_fails(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.READY, attempts=3), reserved=Usage())
    report(store, A, 3, OutcomeStatus.CANCELLED)
    with store.transaction() as uow:
        assert manager().review(uow, NOW) == []
    assert store.snapshot().goal(A).state is GoalState.READY


def test_paused_attempts_do_not_count_against_the_limit(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.READY, attempts=3), reserved=Usage())
    report(store, A, 1, OutcomeStatus.CANCELLED)
    report(store, A, 2, OutcomeStatus.CANCELLED)
    report(store, A, 3, OutcomeStatus.FAILED)
    with store.transaction() as uow:
        assert manager().review(uow, NOW) == []  # one real attempt of three
    assert store.snapshot().goal(A).state is GoalState.READY
