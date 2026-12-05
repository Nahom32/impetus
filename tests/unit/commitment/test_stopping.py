"""Stopping rule, completion, failure, expiry, and cancellation, against every store."""

from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest

from impetus.commitment.manager import CommitmentManager
from impetus.commitment.session import Transition
from impetus.commitment.stopping import CompletionCheck, LatestAttemptSucceeded
from impetus.core.budget import Usage
from impetus.core.ids import EventId, GoalId, JobId, ObjectiveId, attempt_id
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    ConclusionKind,
    DecisionAction,
    Event,
    EventKind,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, OBJ, goal, held, proposal, seed
from tests.unit.commitment.helpers import decision, excluded

A, B = GoalId("a"), GoalId("b")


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


def review(
    store: GoalStore, manager: CommitmentManager | None = None, now: datetime = NOW
) -> list[Transition]:
    with store.transaction() as uow:
        return (manager or CommitmentManager()).review(uow, now)


def working(attempts: int = 1) -> Goal:
    return goal("a", GoalState.ACTIVE, allowance=held(A), attempts=attempts)


# ------------------------------------------------------------------ completion


def test_succeeded_attempt_satisfies_the_active_goal(store: GoalStore) -> None:
    seed(store, working())
    report(store, A, 1, OutcomeStatus.SUCCEEDED)
    assert review(store) == [Transition(A, GoalState.ACTIVE, GoalState.SATISFIED)]
    snap = store.snapshot()
    assert snap.goal(A).allowance is None
    assert snap.objective(OBJ).budget.reserved == Usage()


def test_attempt_in_flight_changes_nothing(store: GoalStore) -> None:
    seed(store, working())
    assert review(store) == []
    report(store, A, 1, OutcomeStatus.PROGRESS)
    assert review(store) == []


def test_failed_attempt_leaves_the_goal_active_to_retry(store: GoalStore) -> None:
    seed(store, working(attempts=1))
    report(store, A, 1, OutcomeStatus.FAILED)
    assert review(store) == []
    assert store.snapshot().goal(A).state is GoalState.ACTIVE


def test_goal_fails_after_its_last_attempt(store: GoalStore) -> None:
    seed(store, working(attempts=3))
    report(store, A, 3, OutcomeStatus.FAILED)
    assert review(store) == [Transition(A, GoalState.ACTIVE, GoalState.CLOSED)]
    closed = store.snapshot().goal(A)
    assert closed.closure_reason is ClosureReason.FAILED
    assert closed.closure_note == "3 attempt(s) did not pass; the last failed"


def test_goal_woken_by_its_last_failed_job_fails_too(store: GoalStore) -> None:
    # A goal whose job ran in the background is woken back to Ready when it
    # finishes; its last failed attempt must close it, not start a fourth.
    seed(store, goal("a", GoalState.READY, attempts=3), reserved=Usage())
    report(store, A, 3, OutcomeStatus.FAILED)
    assert review(store) == [Transition(A, GoalState.READY, GoalState.CLOSED)]
    assert store.snapshot().goal(A).closure_reason is ClosureReason.FAILED


def test_goal_woken_by_a_failed_job_with_attempts_left_stays_ready(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.READY, attempts=1), reserved=Usage())
    report(store, A, 1, OutcomeStatus.FAILED)
    assert review(store) == []
    assert store.snapshot().goal(A).state is GoalState.READY


@dataclass
class NeedsArtifact:
    def passed(self, goal: Goal, latest: Outcome | None, snapshot: Snapshot) -> bool:
        return latest is not None and "table.csv" in latest.artifacts


def test_domain_completion_check(store: GoalStore) -> None:
    assert isinstance(NeedsArtifact(), CompletionCheck)
    assert isinstance(LatestAttemptSucceeded(), CompletionCheck)
    seed(store, working(attempts=1))
    report(store, A, 1, OutcomeStatus.SUCCEEDED)
    strict = CommitmentManager(completion=NeedsArtifact(), max_attempts=1)
    assert review(store, strict) == [Transition(A, GoalState.ACTIVE, GoalState.CLOSED)]


def test_already_done_goal_is_satisfied_on_activation(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.READY, attempts=1), reserved=Usage())
    report(store, A, 1, OutcomeStatus.SUCCEEDED)
    with store.transaction() as uow:
        result = CommitmentManager().apply(uow, decision(DecisionAction.DISPATCH, A))
    assert result.dispatch is None
    assert result.transitions[-1] == Transition(A, GoalState.ACTIVE, GoalState.SATISFIED)
    assert store.snapshot().objective(OBJ).budget.reserved == Usage()


def test_max_attempts_must_be_positive() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        CommitmentManager(max_attempts=0)


# --------------------------------------------------------------------- delivery


def test_deliver_concludes_the_objective(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.SATISFIED), reserved=Usage())
    with store.transaction() as uow:
        CommitmentManager().apply(
            uow, decision(DecisionAction.DELIVER, None, rationale="every goal is finished")
        )
    conclusion = store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.DELIVERED
    assert conclusion.note == "every goal is finished"


def test_delivering_stops_the_objectives_work_still_running(store: GoalStore) -> None:
    running = goal(
        "b",
        GoalState.BLOCKED,
        allowance=held(B),
        attempts=1,
        wake_conditions=(WakeOnJob(JobId("j")),),
        outstanding_jobs=frozenset({JobId("j")}),
    )
    seed(store, goal("a", GoalState.SATISFIED), running)
    with store.transaction() as uow:
        CommitmentManager().apply(uow, decision(DecisionAction.DELIVER, None, rationale="healthy"))
    stopped = store.snapshot().goal(B)
    assert stopped.state is GoalState.CLOSED
    assert stopped.closure_reason is ClosureReason.CANCELLED
    assert stopped.closure_note == "not needed: obj_compare was delivered"
    assert stopped.allowance == held(B)  # kept until the stopped job's usage is settled
    [stop] = store.pending_cancels()
    assert stop.attempt_id == attempt_id(B, 1)


def test_partial_delivery_closes_goals_and_records_what_is_unresolved(store: GoalStore) -> None:
    rerun = goal("b", GoalState.READY, target_outcome="rerun explainer C")
    seed(store, goal("a", GoalState.SATISFIED), rerun, reserved=Usage())
    extra = proposal("add a fourth explainer")
    partial = decision(
        DecisionAction.DELIVER_PARTIAL,
        None,
        excluded(B),
        excluded(extra.dedup_key),
        rationale="every remaining path exceeds the budget",
    )
    with store.transaction() as uow:
        CommitmentManager().apply(uow, partial, [extra])

    snap = store.snapshot()
    closed = snap.goal(B)
    assert closed.closure_reason is ClosureReason.PARTIAL_DELIVERY
    assert closed.closure_note == "rerun explainer C: over budget"
    assert snap.goal(A).state is GoalState.SATISFIED
    conclusion = snap.objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.PARTIAL
    assert conclusion.unresolved == (
        "rerun explainer C: over budget",
        "add a fourth explainer: over budget",
    )


def test_partial_delivery_records_the_goals_that_failed(store: GoalStore) -> None:
    failed = goal(
        "b",
        GoalState.CLOSED,
        target_outcome="diagnose the problem",
        closure_reason=ClosureReason.FAILED,
        closure_note="3 attempt(s) did not pass; the last failed",
    )
    seed(store, goal("a", GoalState.SATISFIED), failed, reserved=Usage())
    partial = decision(DecisionAction.DELIVER_PARTIAL, None, rationale="a goal failed")
    with store.transaction() as uow:
        CommitmentManager().apply(uow, partial)

    conclusion = store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.PARTIAL
    assert conclusion.unresolved == (
        "diagnose the problem: failed (3 attempt(s) did not pass; the last failed)",
    )


# ---------------------------------------------------------------------- expiry


def test_overdue_objective_expires(store: GoalStore) -> None:
    busy = goal("b", GoalState.BLOCKED, allowance=held(B), outstanding_jobs=frozenset({JobId("j")}))
    seed(store, goal("a", GoalState.READY), busy, deadline=NOW + timedelta(hours=1))

    assert review(store, now=NOW + timedelta(hours=1)) == [
        Transition(A, GoalState.READY, GoalState.CLOSED),
        Transition(B, GoalState.BLOCKED, GoalState.CLOSED),
    ]
    snap = store.snapshot()
    assert snap.goal(A).closure_reason is ClosureReason.EXPIRED
    assert snap.goal(B).allowance == held(B)  # its job is still running
    conclusion = snap.objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.EXPIRED


def test_objective_before_its_deadline_does_not_expire(store: GoalStore) -> None:
    seed(store, deadline=NOW + timedelta(hours=1))
    assert review(store, now=NOW) == []
    assert store.snapshot().objective(OBJ).conclusion is None


# ------------------------------------------------------------------ cancellation


def cancellation(goal_id: GoalId | None = None, objective_id: ObjectiveId | None = None) -> Event:
    return Event(
        id=EventId("evt_cancel"),
        kind=EventKind.CANCELLATION,
        occurred_at=NOW,
        provenance=Provenance(source="user", received_at=NOW),
        goal_id=goal_id,
        objective_id=objective_id,
        payload={"principal": "ana", "reason": "no longer needed"},
    )


def test_cancel_a_goal(store: GoalStore) -> None:
    seed(store, working(), goal("b", GoalState.READY))
    with store.transaction() as uow:
        transitions = CommitmentManager().cancel(uow, cancellation(goal_id=A))
    assert transitions == [Transition(A, GoalState.ACTIVE, GoalState.CLOSED)]
    snap = store.snapshot()
    assert snap.goal(A).closure_reason is ClosureReason.CANCELLED
    assert snap.goal(A).closure_note == "no longer needed"
    assert snap.goal(B).state is GoalState.READY
    assert snap.objective(OBJ).conclusion is None


def test_cancel_an_objective(store: GoalStore) -> None:
    seed(store, working(), goal("b", GoalState.READY))
    with store.transaction() as uow:
        CommitmentManager().cancel(uow, cancellation(objective_id=OBJ))
    snap = store.snapshot()
    assert {snap.goal(g).state for g in (A, B)} == {GoalState.CLOSED}
    conclusion = snap.objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.CANCELLED


def test_cancel_ignores_finished_or_unknown_targets(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.SATISFIED), reserved=Usage())
    with store.transaction() as uow:
        assert CommitmentManager().cancel(uow, cancellation(goal_id=A)) == []
        assert CommitmentManager().cancel(uow, cancellation(goal_id=GoalId("gone"))) == []


def test_cancel_requires_a_cancellation(store: GoalStore) -> None:
    seed(store)
    other = Event(
        id=EventId("evt_x"),
        kind=EventKind.TIMER,
        occurred_at=NOW,
        provenance=Provenance(source="timer", received_at=NOW),
    )
    with pytest.raises(ValueError, match="not a cancellation"), store.transaction() as uow:
        CommitmentManager().cancel(uow, other)
