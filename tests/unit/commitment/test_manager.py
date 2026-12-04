"""Applying decisions, against every store."""

import pytest

from impetus.commitment.manager import CommitmentManager
from impetus.commitment.session import Transition
from impetus.core.budget import Allowance, BudgetExceededError, Usage
from impetus.core.ids import AttemptId, EventId, GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    DecisionAction,
    Event,
    EventKind,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeOnGoal,
    WakeOnJob,
)
from tests.factories import HELD, NOW, OBJ, evidence, goal, held, proposal, seed
from tests.unit.commitment.helpers import NEW, chose, decision, excluded, ranked_lower

A, B = GoalId("a"), GoalId("b")


def manager() -> CommitmentManager:
    ids = iter(GoalId(f"goal_{i}") for i in range(1, 100))
    return CommitmentManager(new_goal_id=lambda: next(ids))


# --------------------------------------------------------------------- adoption


def test_selected_proposal_is_adopted_and_activated(store: GoalStore) -> None:
    seed(store, reserved=Usage())
    work = proposal("validate runs", estimated_cost=Usage(gpu_hours=2))
    with store.transaction() as uow:
        result = manager().apply(
            uow, decision(DecisionAction.DISPATCH, NEW, chose(work.dedup_key)), [work]
        )

    assert result.adopted == (NEW,)
    assert result.transitions == (
        Transition(NEW, None, GoalState.CANDIDATE),
        Transition(NEW, GoalState.CANDIDATE, GoalState.READY),
        Transition(NEW, GoalState.READY, GoalState.ACTIVE),
    )
    snap = store.snapshot()
    adopted = snap.goal(NEW)
    assert adopted.state is GoalState.ACTIVE
    assert adopted.target_outcome == "validate runs"
    assert adopted.evidence == work.evidence
    assert adopted.allowance == Allowance(goal_id=NEW, amount=Usage(gpu_hours=2))
    assert snap.objective(OBJ).budget.reserved == Usage(gpu_hours=2)
    assert [d.id for d in store.decisions()] == [result.decision.id]


def test_eligible_proposals_are_adopted_and_excluded_ones_are_not(store: GoalStore) -> None:
    seed(store, reserved=Usage())
    chosen, runner_up, too_big = proposal("a"), proposal("b"), proposal("c")
    alternatives = (
        chose(chosen.dedup_key),
        ranked_lower(runner_up.dedup_key),
        excluded(too_big.dedup_key),
    )
    with store.transaction() as uow:
        result = manager().apply(
            uow, decision(DecisionAction.DISPATCH, NEW, *alternatives), [chosen, runner_up, too_big]
        )

    assert result.adopted == (NEW, GoalId("goal_1"))
    snap = store.snapshot()
    assert snap.goal(GoalId("goal_1")).state is GoalState.READY
    assert snap.goal(GoalId("goal_1")).target_outcome == "b"
    assert snap.open_goal_for(too_big.dedup_key) is None


def test_proposals_for_open_goals_add_their_evidence(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.READY, target_outcome="validate runs"), reserved=Usage())
    again = proposal(
        "Validate runs", evidence=(evidence("splits differ"),), unlocks=frozenset({"table"})
    )
    with store.transaction() as uow:
        manager().apply(uow, decision(DecisionAction.WAIT, None, objective_id=None), [again])
    stored = store.snapshot().goal(A)
    assert evidence("splits differ") in stored.evidence
    assert stored.unlocks == {"table"}
    assert stored.state is GoalState.READY


# --------------------------------------------------------------------- dispatch


def test_dispatching_suspends_an_idle_active_goal(store: GoalStore) -> None:
    seed(
        store,
        goal("a", GoalState.ACTIVE, allowance=held(A)),
        goal("b", GoalState.READY),
        reserved=HELD,
    )
    with store.transaction() as uow:
        result = manager().apply(
            uow, decision(DecisionAction.DISPATCH, B, chose(B), rationale="deadline threat")
        )

    assert result.transitions == (
        Transition(A, GoalState.ACTIVE, GoalState.SUSPENDED),
        Transition(B, GoalState.READY, GoalState.ACTIVE),
    )
    snap = store.snapshot()
    suspended = snap.goal(A)
    assert suspended.wake_conditions == (WakeOnGoal(B),)
    assert suspended.checkpoint is not None
    assert suspended.checkpoint.summary == "interrupted by b: deadline threat"
    assert suspended.allowance is None
    assert snap.goal(B).state is GoalState.ACTIVE
    assert snap.objective(OBJ).budget.reserved == Usage(gpu_hours=1)


def test_dispatching_blocks_an_active_goal_waiting_on_its_job(store: GoalStore) -> None:
    busy = goal("a", GoalState.ACTIVE, allowance=held(A), outstanding_jobs=frozenset({JobId("j")}))
    seed(store, busy, goal("b", GoalState.READY), reserved=HELD)
    with store.transaction() as uow:
        manager().apply(uow, decision(DecisionAction.DISPATCH, B, chose(B)))
    snap = store.snapshot()
    assert snap.goal(A).state is GoalState.BLOCKED
    assert snap.goal(A).wake_conditions == (WakeOnJob(JobId("j")),)
    assert snap.goal(A).allowance == held(A)
    assert snap.objective(OBJ).budget.reserved == HELD + Usage(gpu_hours=1)


def test_dispatch_refuses_a_waiting_goal(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.BLOCKED), reserved=Usage())
    with pytest.raises(ValueError, match="it is blocked"), store.transaction() as uow:
        manager().apply(uow, decision(DecisionAction.DISPATCH, A, chose(A)))


def test_a_failed_application_writes_nothing(store: GoalStore) -> None:
    seed(store, reserved=Usage(gpu_hours=9.5))
    work = proposal("huge", estimated_cost=Usage(gpu_hours=5))
    with pytest.raises(BudgetExceededError), store.transaction() as uow:
        manager().apply(uow, decision(DecisionAction.DISPATCH, NEW, chose(work.dedup_key)), [work])
    snap = store.snapshot()
    assert snap.goals == {}
    assert snap.objective(OBJ).budget.reserved == Usage(gpu_hours=9.5)
    assert store.decisions() == []


# ------------------------------------------------------------- wait / continue


def test_wait_blocks_the_active_goal_on_its_jobs(store: GoalStore) -> None:
    busy = goal("a", GoalState.ACTIVE, allowance=held(A), outstanding_jobs=frozenset({JobId("j")}))
    seed(store, busy)
    with store.transaction() as uow:
        result = manager().apply(uow, decision(DecisionAction.WAIT, None))
    assert result.transitions == (Transition(A, GoalState.ACTIVE, GoalState.BLOCKED),)
    assert store.snapshot().goal(A).wake_conditions == (WakeOnJob(JobId("j")),)


def test_wait_without_an_active_goal_records_only(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.BLOCKED), reserved=Usage())
    with store.transaction() as uow:
        result = manager().apply(uow, decision(DecisionAction.WAIT, None))
    assert result.transitions == ()
    assert len(store.decisions()) == 1


# ------------------------------------------------------------ dispatch requests


def outcome_event(goal_id: GoalId, attempt: int, status: OutcomeStatus) -> Event:
    return Event(
        id=EventId(f"evt_{goal_id}_{attempt}_{status}"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(goal_id=goal_id, attempt_id=attempt_id(goal_id, attempt), status=status),
    )


def test_dispatch_emits_a_durable_request(store: GoalStore) -> None:
    seed(store, reserved=Usage())
    work = proposal("validate runs", estimated_cost=Usage(gpu_hours=2))
    with store.transaction() as uow:
        result = manager().apply(
            uow, decision(DecisionAction.DISPATCH, NEW, chose(work.dedup_key)), [work]
        )

    request = result.dispatch
    assert request is not None
    assert request.attempt_id == AttemptId("goal_new/attempt-1")
    assert request.goal_id == NEW
    assert request.decision_id == result.decision.id
    assert request.allowance == Allowance(goal_id=NEW, amount=Usage(gpu_hours=2))
    assert request.requested_at == NOW
    assert store.pending_dispatches() == [request]
    assert store.snapshot().goal(NEW).attempts == 1


def test_request_is_not_written_if_the_transaction_fails(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.READY), reserved=Usage())

    def apply_then_crash() -> None:
        with store.transaction() as uow:
            manager().apply(uow, decision(DecisionAction.DISPATCH, A, chose(A)))
            raise RuntimeError("crash before commit")

    with pytest.raises(RuntimeError):
        apply_then_crash()
    assert store.pending_dispatches() == []
    assert store.decisions() == []
    assert store.snapshot().goal(A).state is GoalState.READY


def test_continue_while_an_attempt_is_in_flight_sends_nothing(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.ACTIVE, allowance=held(A), attempts=1))
    with store.transaction() as uow:
        result = manager().apply(uow, decision(DecisionAction.CONTINUE, A, chose(A)))
    assert result.dispatch is None
    assert store.pending_dispatches() == []


def test_continue_after_a_failed_attempt_starts_another(store: GoalStore) -> None:
    seed(
        store,
        goal(
            "a",
            GoalState.ACTIVE,
            allowance=held(A, Usage()),
            attempts=1,
            estimated_cost=Usage(gpu_hours=2),
        ),
        reserved=Usage(),
    )
    with store.transaction() as uow:
        uow.record_event(outcome_event(A, 1, OutcomeStatus.FAILED))
    with store.transaction() as uow:
        result = manager().apply(uow, decision(DecisionAction.CONTINUE, A, chose(A)))

    assert result.dispatch is not None
    assert result.dispatch.attempt_id == AttemptId("a/attempt-2")
    assert result.dispatch.allowance.amount == Usage(gpu_hours=2)
    assert store.snapshot().objective(OBJ).budget.reserved == Usage(gpu_hours=2)


def test_redispatching_the_active_goal_behaves_like_continue(store: GoalStore) -> None:
    seed(store, goal("a", GoalState.ACTIVE, allowance=held(A), attempts=1))
    with store.transaction() as uow:
        result = manager().apply(uow, decision(DecisionAction.DISPATCH, A, chose(A)))
    assert result.dispatch is None
    assert result.transitions == ()
