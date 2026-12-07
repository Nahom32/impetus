"""The GoalStore contract, run against every implementation."""

from dataclasses import replace
from datetime import timedelta

import pytest

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import (
    AttemptId,
    DecisionId,
    DedupKey,
    EventId,
    GoalId,
    ObjectiveId,
    SnapshotId,
)
from impetus.core.lifecycle import ClosureReason, GoalState, LifecycleError
from impetus.core.protocols import ConflictError, GoalStore, StoreError, UnitOfWork
from impetus.core.records import (
    Alternative,
    CancelRequest,
    Checkpoint,
    Decision,
    DecisionAction,
    DispatchRequest,
    Event,
    EventKind,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeAt,
    WakeOnEvent,
    WakeOnGoal,
    WakeOnJob,
)
from tests.factories import JOB, NOW, OBJ, evidence, goal, objective, state_requirements

A, B = GoalId("a"), GoalId("b")


# ---------------------------------------------------------------------- helpers


def seeded(store: GoalStore, *goal_ids: str) -> GoalStore:
    with store.transaction() as uow:
        uow.save_objective(objective())
        for goal_id in goal_ids:
            uow.save_goal(goal(goal_id))
    return store


def walk(uow: UnitOfWork, start: Goal, *states: GoalState) -> Goal:
    """Save ``start`` moved through ``states`` with each state's required fields."""
    current = start
    for state in states:
        fields = state_requirements(current.id, state)
        current = current.transition(state, **fields)
        uow.save_goal(current)
    return current


def decision(decision_id: str = "dec_1", **overrides: object) -> Decision:
    fields: dict[str, object] = {
        "id": DecisionId(decision_id),
        "trigger": EventId("evt_1"),
        "action": DecisionAction.DISPATCH,
        "rationale": "validate while the third run is queued",
        "decided_at": NOW,
        "budgets": {OBJ: Budget(limit=Usage(gpu_hours=10), reserved=Usage(gpu_hours=1))},
        "goal_id": A,
    }
    return Decision(**(fields | overrides))  # type: ignore[arg-type]


def dispatch(attempt: int = 1, goal_id: GoalId = A, decision_id: str = "dec_1") -> DispatchRequest:
    return DispatchRequest(
        attempt_id=AttemptId(f"{goal_id}/attempt-{attempt}"),
        goal_id=goal_id,
        decision_id=DecisionId(decision_id),
        allowance=Allowance(goal_id=goal_id, amount=Usage(gpu_hours=1)),
        requested_at=NOW,
    )


def event(event_id: str = "evt_1", **overrides: object) -> Event:
    fields: dict[str, object] = {
        "id": EventId(event_id),
        "kind": EventKind.OBSERVATION,
        "occurred_at": NOW,
        "provenance": Provenance(source="test", received_at=NOW),
    }
    return Event(**(fields | overrides))  # type: ignore[arg-type]


# --------------------------------------------------------------- transactions


def test_conforms_to_protocols(store: GoalStore) -> None:
    assert isinstance(store, GoalStore)
    with store.transaction() as uow:
        assert isinstance(uow, UnitOfWork)


def test_nested_transactions_refused(store: GoalStore) -> None:
    with store.transaction(), pytest.raises(StoreError, match="nested"):
        store.transaction().__enter__()


def test_unit_of_work_unusable_after_exit(store: GoalStore) -> None:
    with store.transaction() as uow:
        pass
    with pytest.raises(StoreError, match="ended"):
        uow.snapshot()


def test_empty_store(store: GoalStore) -> None:
    assert not store.snapshot().goals
    assert store.pending_dispatches() == []
    assert store.decisions() == []


def test_snapshot_uses_store_clock(store: GoalStore, clock: ManualClock) -> None:
    clock.advance(timedelta(minutes=3))
    assert store.snapshot().taken_at == clock.now()


# ----------------------------------------------------------------- objectives


def test_objective_insert_and_update(store: GoalStore) -> None:
    seeded(store)
    spent = objective(budget=Budget(limit=Usage(gpu_hours=10), spent=Usage(gpu_hours=4)))
    with store.transaction() as uow:
        uow.save_objective(spent)
    assert store.snapshot().objective(OBJ) == spent


def test_objective_round_trips(store: GoalStore) -> None:
    rich = objective(
        deadline=NOW + timedelta(hours=1), permitted_capabilities=frozenset({"run", "validate"})
    )
    with store.transaction() as uow:
        uow.save_objective(rich)
    assert store.snapshot().objective(OBJ) == rich


# ---------------------------------------------------------------------- goals


def test_goal_round_trips_every_field(store: GoalStore) -> None:
    seeded(store, "dep")
    with store.transaction() as uow:
        uow.save_goal(
            goal(
                "a",
                dependencies=frozenset({GoalId("dep")}),
                evidence=(evidence("first"), evidence("second", refs=("x",), data={"n": 1})),
                unlocks=frozenset({"report", "table"}),
            )
        )
        uow.save_goal(goal("a", GoalState.READY, dependencies=frozenset({GoalId("dep")})))
    with store.transaction() as uow:
        ready = uow.snapshot().goal(A)
        active = ready.transition(
            GoalState.ACTIVE,
            allowance=Allowance(goal_id=A, amount=Usage(gpu_hours=2, usd=0.5)),
            outstanding_jobs=frozenset({JOB}),
            attempts=2,
        )
        uow.save_goal(active)
        blocked = active.transition(
            GoalState.BLOCKED,
            checkpoint=Checkpoint(summary="waiting", saved_at=NOW, data={"step": [1, 2]}),
            wake_conditions=(
                WakeOnJob(JOB),
                WakeOnGoal(GoalId("dep")),
                WakeAt(NOW),
                WakeOnEvent(EventKind.USER_REQUEST),
            ),
        )
        uow.save_goal(blocked)
    assert store.snapshot().goal(A) == blocked


def test_new_goal_must_be_candidate(store: GoalStore) -> None:
    seeded(store)
    with pytest.raises(StoreError, match="candidate"), store.transaction() as uow:
        uow.save_goal(goal("a", GoalState.READY))


@pytest.mark.parametrize(
    "path",
    [
        (GoalState.READY, GoalState.ACTIVE, GoalState.SATISFIED),
        (GoalState.READY, GoalState.ACTIVE, GoalState.SUSPENDED, GoalState.READY),
        (GoalState.READY, GoalState.ACTIVE, GoalState.BLOCKED, GoalState.CLOSED),
        (GoalState.CLOSED,),
    ],
    ids=lambda path: "->".join(path),
)
def test_legal_paths_persist(store: GoalStore, path: tuple[GoalState, ...]) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        final = walk(uow, uow.snapshot().goal(A), *path)
    assert store.snapshot().goal(A) == final


def test_illegal_transition_refused(store: GoalStore) -> None:
    seeded(store, "a")
    with pytest.raises(LifecycleError), store.transaction() as uow:
        uow.save_goal(goal("a", GoalState.SATISFIED))
    assert store.snapshot().goal(A).state is GoalState.CANDIDATE


def test_same_state_update_allowed(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.save_goal(goal("a", attempts=3, closure_note="noted"))
    assert store.snapshot().goal(A).attempts == 3


@pytest.mark.parametrize(
    "change",
    [{"target_outcome": "something else"}, {"objective_id": ObjectiveId("obj_other")}],
    ids=["outcome", "objective"],
)
def test_goal_identity_is_immutable(store: GoalStore, change: dict[str, object]) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.save_objective(objective(id=ObjectiveId("obj_other")))
    with pytest.raises(StoreError, match="cannot change"), store.transaction() as uow:
        uow.save_goal(goal("a", **change))  # type: ignore[arg-type]


def test_unknown_objective_refused(store: GoalStore) -> None:
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.save_goal(goal("a"))


def test_unknown_dependency_refused(store: GoalStore) -> None:
    seeded(store)
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.save_goal(goal("a", dependencies=frozenset({GoalId("ghost")})))


def test_second_active_goal_refused(store: GoalStore) -> None:
    seeded(store, "a", "b")
    with store.transaction() as uow:
        walk(uow, uow.snapshot().goal(A), GoalState.READY, GoalState.ACTIVE)
        walk(uow, uow.snapshot().goal(B), GoalState.READY)
    with pytest.raises(StoreError), store.transaction() as uow:
        walk(uow, uow.snapshot().goal(B), GoalState.ACTIVE)


def test_switching_active_goal(store: GoalStore) -> None:
    seeded(store, "a", "b")
    with store.transaction() as uow:
        walk(uow, uow.snapshot().goal(A), GoalState.READY, GoalState.ACTIVE)
        walk(uow, uow.snapshot().goal(B), GoalState.READY)
    with store.transaction() as uow:
        walk(uow, uow.snapshot().goal(A), GoalState.SUSPENDED)
        walk(uow, uow.snapshot().goal(B), GoalState.ACTIVE)
    active = store.snapshot().active_goal
    assert active is not None
    assert active.id == B


def test_duplicate_open_outcome_refused(store: GoalStore) -> None:
    seeded(store, "a")
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.save_goal(goal("b", target_outcome="Outcome of  A"))


def test_closed_goal_frees_its_outcome(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        walk(uow, uow.snapshot().goal(A), GoalState.CLOSED)
        uow.save_goal(goal("b", target_outcome="outcome of a"))
    snapshot = store.snapshot()
    assert snapshot.goal(A).closure_reason is ClosureReason.CANCELLED
    assert snapshot.open_goal_for(snapshot.goal(B).dedup_key) == snapshot.goal(B)


def test_job_outstanding_on_two_goals_refused(store: GoalStore) -> None:
    seeded(store, "a", "b")
    with store.transaction() as uow:
        uow.save_goal(goal("a", outstanding_jobs=frozenset({JOB})))
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.save_goal(goal("b", outstanding_jobs=frozenset({JOB})))


# --------------------------------------------------------------------- events


def test_events_recorded_once(store: GoalStore) -> None:
    with store.transaction() as uow:
        assert uow.record_event(event())
        assert not uow.record_event(event())
    with store.transaction() as uow:
        assert not uow.record_event(event())
        assert uow.record_event(event("evt_2"))


def test_has_event_sees_only_committed_events(store: GoalStore) -> None:
    assert not store.has_event(EventId("evt_1"))
    with store.transaction() as uow:
        uow.record_event(event())
        with pytest.raises(StoreError, match="unit of work"):
            store.has_event(EventId("evt_1"))
    assert store.has_event(EventId("evt_1"))
    assert not store.has_event(EventId("evt_2"))


def test_an_event_can_be_read_back_by_its_id(store: GoalStore) -> None:
    recorded = event(goal_id=A)
    assert store.event(EventId("evt_1")) is None
    with store.transaction() as uow:
        uow.record_event(recorded)
        with pytest.raises(StoreError, match="unit of work"):
            store.event(EventId("evt_1"))
    assert store.event(EventId("evt_1")) == recorded
    assert store.event(EventId("evt_2")) is None


def test_events_for_a_goal_in_recording_order(store: GoalStore) -> None:
    with store.transaction() as uow:
        uow.record_event(event("evt_2", goal_id=A))
        uow.record_event(event("evt_1", goal_id=B))
        uow.record_event(event("evt_3"))
    with store.transaction() as uow:
        uow.record_event(outcome_event("evt_4"))
    assert [e.id for e in store.events_for(A)] == ["evt_2", "evt_4"]
    assert [e.id for e in store.events_for(B)] == ["evt_1"]
    assert store.events_for(GoalId("ghost")) == []


def test_rolled_back_event_can_be_recorded_again(store: GoalStore) -> None:
    def record_then_fail() -> None:
        with store.transaction() as uow:
            uow.record_event(event())
            raise RuntimeError("crash before commit")

    with pytest.raises(RuntimeError):
        record_then_fail()
    with store.transaction() as uow:
        assert uow.record_event(event())


def test_event_for_unknown_goal_is_accepted(store: GoalStore) -> None:
    late = event(
        kind=EventKind.OUTCOME,
        outcome=Outcome(
            goal_id=GoalId("long_gone"),
            attempt_id=AttemptId("long_gone/attempt-1"),
            status=OutcomeStatus.SUCCEEDED,
            usage=Usage(gpu_hours=1),
        ),
    )
    with store.transaction() as uow:
        assert uow.record_event(late)


def outcome_event(
    event_id: str, attempt: str = "a/attempt-1", status: OutcomeStatus = OutcomeStatus.PROGRESS
) -> Event:
    return event(
        event_id,
        kind=EventKind.OUTCOME,
        outcome=Outcome(goal_id=A, attempt_id=AttemptId(attempt), status=status),
    )


def test_outcomes_for_an_attempt_in_recording_order(store: GoalStore) -> None:
    first, second = outcome_event("evt_2"), outcome_event("evt_1", status=OutcomeStatus.FAILED)
    with store.transaction() as uow:
        uow.record_event(first)
        uow.record_event(event("evt_3"))
        uow.record_event(outcome_event("evt_4", attempt="a/attempt-2"))
    with store.transaction() as uow:
        uow.record_event(second)
        assert uow.outcomes_for(AttemptId("a/attempt-1")) == [first, second]
        assert uow.outcomes_for(AttemptId("a/attempt-3")) == []


def test_outcomes_for_ignores_rolled_back_events(store: GoalStore) -> None:
    def record_then_fail() -> None:
        with store.transaction() as uow:
            uow.record_event(outcome_event("evt_1"))
            raise RuntimeError("crash before commit")

    with pytest.raises(RuntimeError):
        record_then_fail()
    with store.transaction() as uow:
        assert uow.outcomes_for(AttemptId("a/attempt-1")) == []


# ------------------------------------------------------------------ decisions


def test_decisions_round_trip_in_order(store: GoalStore) -> None:
    seeded(store, "a")
    first = decision(
        alternatives=(
            Alternative(subject=A, selected=True, reason="unblocks the comparison"),
            Alternative(
                subject=DedupKey("dk_x"),
                selected=False,
                reason="out of scope",
                urgency="takes 45 min and the deadline is in 1 h",
            ),
        )
    )
    second = decision(
        "dec_2", action=DecisionAction.DELIVER_PARTIAL, goal_id=None, objective_id=OBJ
    )
    with store.transaction() as uow:
        uow.record_decision(first)
        uow.record_decision(second)
    assert store.decisions() == [first, second]


def test_duplicate_decision_refused(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.record_decision(decision())
    with pytest.raises(ConflictError), store.transaction() as uow:
        uow.record_decision(decision())


# ------------------------------------------------------------------ snapshots


def test_a_recorded_snapshot_loads_back_with_its_records(
    store: GoalStore, clock: ManualClock
) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        walk(uow, uow.snapshot().goal(A), GoalState.READY)
        taken = uow.snapshot()
        snapshot_id = uow.record_snapshot(taken)
    clock.advance(timedelta(minutes=5))
    with store.transaction() as uow:
        walk(uow, uow.snapshot().goal(A), GoalState.ACTIVE)

    loaded = store.load_snapshot(snapshot_id)
    assert loaded is not None
    assert loaded.taken_at == NOW
    assert dict(loaded.goals) == dict(taken.goals)
    assert loaded.goal(A).state is GoalState.READY
    assert dict(loaded.objectives) == dict(taken.objectives)
    assert store.load_snapshot(SnapshotId("snap_unknown")) is None


def test_the_same_state_is_recorded_once(store: GoalStore, clock: ManualClock) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        first = uow.record_snapshot(uow.snapshot())
    clock.advance(timedelta(minutes=5))
    with store.transaction() as uow:
        again = uow.record_snapshot(uow.snapshot())
        walk(uow, uow.snapshot().goal(A), GoalState.READY)
        changed = uow.record_snapshot(uow.snapshot())
    assert again == first
    assert changed != first
    loaded = store.load_snapshot(first)
    assert loaded is not None
    assert loaded.taken_at == NOW  # as first recorded


def test_a_decision_keeps_its_snapshot_reference(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        snapshot_id = uow.record_snapshot(uow.snapshot())
        uow.record_decision(decision(snapshot_id=snapshot_id))
    [recorded] = store.decisions()
    assert recorded.snapshot_id == snapshot_id


def test_a_decision_citing_an_unrecorded_snapshot_is_refused(store: GoalStore) -> None:
    seeded(store, "a")
    with pytest.raises(StoreError, match="unrecorded snapshot"), store.transaction() as uow:
        uow.record_decision(decision(snapshot_id=SnapshotId("snap_missing")))


def test_decision_for_unknown_goal_refused(store: GoalStore) -> None:
    seeded(store)
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.record_decision(decision(goal_id=GoalId("ghost")))


# ----------------------------------------------------------------- dispatches


def test_decision_transition_and_dispatch_commit_together(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        active = walk(uow, uow.snapshot().goal(A), GoalState.READY, GoalState.ACTIVE)
        uow.record_decision(decision())
        uow.enqueue_dispatch(dispatch())
    assert store.snapshot().goal(A) == active
    assert [d.id for d in store.decisions()] == ["dec_1"]
    assert store.pending_dispatches() == [dispatch()]


def test_failed_transaction_leaves_no_dispatch(store: GoalStore) -> None:
    seeded(store, "a")

    def dispatch_then_crash() -> None:
        with store.transaction() as uow:
            walk(uow, uow.snapshot().goal(A), GoalState.READY, GoalState.ACTIVE)
            uow.record_decision(decision())
            uow.enqueue_dispatch(dispatch())
            raise RuntimeError("crash before commit")

    with pytest.raises(RuntimeError):
        dispatch_then_crash()
    assert store.pending_dispatches() == []
    assert store.decisions() == []
    assert store.snapshot().goal(A).state is GoalState.CANDIDATE


def test_a_snapshot_records_when_the_active_attempt_started(store: GoalStore) -> None:
    seeded(store, "a", "b")
    assert store.snapshot().started == {}
    later = replace(dispatch(2), requested_at=NOW + timedelta(minutes=40))
    with store.transaction() as uow:
        active = walk(uow, uow.snapshot().goal(A), GoalState.READY, GoalState.ACTIVE)
        uow.save_goal(replace(active, attempts=2))
        uow.record_decision(decision())
        uow.enqueue_dispatch(dispatch(1))  # an earlier attempt
        uow.enqueue_dispatch(later)  # the current one
        uow.enqueue_dispatch(dispatch(1, goal_id=B))  # another goal's, not active
    snapshot = store.snapshot()
    assert snapshot.started == {A: NOW + timedelta(minutes=40)}
    assert snapshot.started_at(A) == NOW + timedelta(minutes=40)
    assert snapshot.started_at(B) is None


def test_no_start_is_recorded_without_the_attempts_dispatch_request(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        active = walk(uow, uow.snapshot().goal(A), GoalState.READY, GoalState.ACTIVE)
        uow.save_goal(replace(active, attempts=1))
    assert store.snapshot().started == {}


def test_pending_dispatches_in_request_order(store: GoalStore) -> None:
    seeded(store, "a", "b")
    with store.transaction() as uow:
        uow.record_decision(decision())
        for request in (dispatch(1), dispatch(1, goal_id=B), dispatch(2)):
            uow.enqueue_dispatch(request)
    assert [r.attempt_id for r in store.pending_dispatches()] == [
        "a/attempt-1",
        "b/attempt-1",
        "a/attempt-2",
    ]


def test_mark_dispatched(store: GoalStore, clock: ManualClock) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.record_decision(decision())
        uow.enqueue_dispatch(dispatch())
    sent_at = clock.advance(timedelta(seconds=5))
    with store.transaction() as uow:
        sent = uow.mark_dispatched(dispatch().attempt_id)
        assert uow.mark_dispatched(dispatch().attempt_id) == sent  # idempotent
    assert sent.sent_at == sent_at
    assert store.pending_dispatches() == []
    assert store.dispatch_request(dispatch().attempt_id) == sent


def test_mark_unknown_dispatch_refused(store: GoalStore) -> None:
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.mark_dispatched(AttemptId("nope"))


def test_dispatch_request_lookup(store: GoalStore) -> None:
    assert store.dispatch_request(AttemptId("nope")) is None


def test_duplicate_dispatch_refused(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.record_decision(decision())
        uow.enqueue_dispatch(dispatch())
    with pytest.raises(ConflictError), store.transaction() as uow:
        uow.enqueue_dispatch(dispatch())


@pytest.mark.parametrize(
    "request_",
    [dispatch(goal_id=GoalId("ghost")), dispatch(decision_id="dec_missing")],
    ids=["unknown-goal", "unknown-decision"],
)
def test_dispatch_references_must_exist(store: GoalStore, request_: DispatchRequest) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.record_decision(decision())
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.enqueue_dispatch(request_)


def test_new_dispatch_must_be_unsent(store: GoalStore) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        uow.record_decision(decision())
    already_sent = DispatchRequest(
        attempt_id=AttemptId("a/attempt-1"),
        goal_id=A,
        decision_id=DecisionId("dec_1"),
        allowance=Allowance(goal_id=A, amount=Usage()),
        requested_at=NOW,
        sent_at=NOW,
    )
    with pytest.raises(StoreError, match="sent"), store.transaction() as uow:
        uow.enqueue_dispatch(already_sent)


# ------------------------------------------------------------- cancellations


def cancel(attempt: str = "a/attempt-1", goal_id: GoalId = A) -> CancelRequest:
    return CancelRequest(
        attempt_id=AttemptId(attempt),
        goal_id=goal_id,
        reason="cancelled: not needed",
        requested_at=NOW,
    )


def test_cancel_requests_are_durable_and_requested_once(
    store: GoalStore, clock: ManualClock
) -> None:
    seeded(store, "a")
    with store.transaction() as uow:
        assert uow.enqueue_cancel(cancel())
        assert not uow.enqueue_cancel(cancel())  # already requested
        assert uow.enqueue_cancel(cancel("a/attempt-2"))
    assert [r.attempt_id for r in store.pending_cancels()] == ["a/attempt-1", "a/attempt-2"]
    assert store.cancel_request(AttemptId("a/attempt-1")) == cancel()
    assert store.cancel_request(AttemptId("a/attempt-9")) is None

    clock.advance(timedelta(minutes=1))
    with store.transaction() as uow:
        sent = uow.mark_cancel_sent(AttemptId("a/attempt-1"))
        assert sent.sent_at == clock.now()
        assert uow.mark_cancel_sent(AttemptId("a/attempt-1")) == sent  # idempotent
    assert [r.attempt_id for r in store.pending_cancels()] == ["a/attempt-2"]


def test_a_cancel_request_rolls_back_with_its_transaction(store: GoalStore) -> None:
    seeded(store, "a")

    def request_then_fail() -> None:
        with store.transaction() as uow:
            uow.enqueue_cancel(cancel())
            raise RuntimeError("crash before commit")

    with pytest.raises(RuntimeError):
        request_then_fail()
    assert store.pending_cancels() == []


def test_cancel_requests_must_name_a_known_goal(store: GoalStore) -> None:
    seeded(store)
    with pytest.raises(StoreError), store.transaction() as uow:
        uow.enqueue_cancel(cancel(goal_id=GoalId("ghost")))
    with pytest.raises(StoreError, match="no cancellation"), store.transaction() as uow:
        uow.mark_cancel_sent(AttemptId("a/attempt-1"))
