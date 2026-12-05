"""Applying events to the store, against every store implementation."""

from datetime import timedelta
from typing import Any

import pytest

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    Checkpoint,
    EventKind,
    Goal,
    OutcomeStatus,
    WakeAt,
    WakeOnEvent,
    WakeOnGoal,
    WakeOnJob,
)
from impetus.events.apply import EventProcessor
from impetus.events.sources.callback import Callback
from impetus.events.sources.observation import Observation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest
from tests.factories import HELD, JOB, NOW, OBJ, evidence, goal, held, seed

A, B, C = GoalId("a"), GoalId("b"), GoalId("c")
ATTEMPT = AttemptId("a/attempt-1")


@pytest.fixture
def processor(store: GoalStore, clock: ManualClock) -> EventProcessor:
    return EventProcessor(store, clock)


def report(status: OutcomeStatus = OutcomeStatus.SUCCEEDED, **overrides: Any) -> Callback:
    fields: dict[str, Any] = {
        "goal_id": A,
        "attempt_id": ATTEMPT,
        "status": status,
        "reported_at": NOW,
        "job_id": JOB,
        "usage": Usage(gpu_hours=2),
    }
    return Callback(**(fields | overrides))


def blocked_on_job(goal_id: str = "a") -> Goal:
    gid = GoalId(goal_id)
    return goal(
        goal_id,
        GoalState.BLOCKED,
        allowance=held(gid),
        wake_conditions=(WakeOnJob(JOB),),
        outstanding_jobs=frozenset({JOB}),
    )


# ----------------------------------------------------------------- evidence


def test_observation_attaches_evidence_to_its_goal(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, goal("a"))
    raw = Observation(source="checker", claim="splits differ", observed_at=NOW, goal_id=A)
    applied = processor.ingest(raw)
    assert applied.result is not None
    assert applied.result.updated == {A}
    [attached] = store.snapshot().goal(A).evidence[-1:]
    assert (attached.source, attached.claim) == ("checker", "splits differ")


def test_observation_for_unknown_goal_is_noted(store: GoalStore, processor: EventProcessor) -> None:
    seed(store)
    raw = Observation(source="checker", claim="x", observed_at=NOW, goal_id=GoalId("nope"))
    applied = processor.ingest(raw)
    assert applied.result is not None
    assert "unknown goal" in applied.result.notes[0]


def test_observation_without_goal_changes_nothing(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, goal("a"))
    before = store.snapshot().goal(A)
    processor.ingest(Observation(source="checker", claim="x", observed_at=NOW, objective_id=OBJ))
    assert store.snapshot().goal(A) == before


def test_progress_attaches_evidence_and_registers_its_job(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, goal("a", GoalState.ACTIVE, allowance=held(A)))
    progress = report(OutcomeStatus.PROGRESS, evidence=(evidence("epoch 3 done"),))
    applied = processor.ingest(progress)
    assert applied.result is not None
    assert applied.result.settled is None
    stored = store.snapshot().goal(A)
    assert stored.outstanding_jobs == {JOB}
    assert evidence("epoch 3 done") in stored.evidence
    assert stored.allowance == held(A)
    assert store.snapshot().objective(OBJ).budget.spent == Usage()


def test_progress_does_not_steal_another_goals_job(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, blocked_on_job("b"), goal("a", GoalState.READY), reserved=HELD)
    applied = processor.ingest(report(OutcomeStatus.PROGRESS))
    assert applied.result is not None
    assert "already outstanding on b" in applied.result.notes[0]
    assert store.snapshot().goal(A).outstanding_jobs == frozenset()


def test_repeated_evidence_is_not_duplicated(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, goal("a", GoalState.ACTIVE, allowance=held(A)))
    processor.ingest(report(OutcomeStatus.PROGRESS, evidence=(evidence("x"),), sequence=1))
    processor.ingest(report(OutcomeStatus.PROGRESS, evidence=(evidence("x"),), sequence=2))
    assert store.snapshot().goal(A).evidence.count(evidence("x")) == 1


# ------------------------------------------------------------------- usage


def test_final_outcome_settles_usage(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, blocked_on_job())
    applied = processor.ingest(report(artifacts=("results.csv",)))
    assert applied.result is not None
    assert applied.result.settled == Usage(gpu_hours=2)
    snap = store.snapshot()
    budget = snap.objective(OBJ).budget
    assert (budget.spent, budget.reserved) == (Usage(gpu_hours=2), Usage(gpu_hours=1))
    stored = snap.goal(A)
    assert stored.allowance == held(A, Usage(gpu_hours=1))
    assert stored.outstanding_jobs == frozenset()
    result = stored.evidence[-1]
    assert result.claim == f"attempt {ATTEMPT} succeeded"
    assert result.refs == ("results.csv",)


def test_overrun_is_spent_and_allowance_exhausted(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, blocked_on_job())
    processor.ingest(report(OutcomeStatus.FAILED, usage=Usage(gpu_hours=5, api_calls=7)))
    snap = store.snapshot()
    budget = snap.objective(OBJ).budget
    assert budget.spent == Usage(gpu_hours=5, api_calls=7)
    assert budget.reserved == Usage()
    assert snap.goal(A).allowance == held(A, Usage())


def test_usage_without_allowance_is_spent(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, goal("a", GoalState.READY), reserved=Usage())
    processor.ingest(report())
    assert store.snapshot().objective(OBJ).budget.spent == Usage(gpu_hours=2)
    assert store.snapshot().goal(A).allowance is None


def test_outcome_for_unknown_goal_is_recorded_only(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store)
    applied = processor.ingest(report(goal_id=GoalId("nope"), attempt_id=AttemptId("nope/1")))
    assert applied.result is not None
    assert not applied.duplicate
    assert applied.result.settled is None
    assert "unknown goal" in applied.result.notes[0]


# -------------------------------------------------------------------- wake


def test_final_outcome_wakes_the_goal_blocked_on_its_job(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, blocked_on_job())
    applied = processor.ingest(report())
    assert applied.result is not None
    assert applied.result.woken == (A,)
    stored = store.snapshot().goal(A)
    assert stored.state is GoalState.READY
    assert stored.wake_conditions == ()


def test_progress_does_not_wake(store: GoalStore, processor: EventProcessor) -> None:
    seed(store, blocked_on_job())
    processor.ingest(report(OutcomeStatus.PROGRESS))
    assert store.snapshot().goal(A).state is GoalState.BLOCKED


def test_waking_cascades_to_dependents(store: GoalStore, processor: EventProcessor) -> None:
    waiting_on_a = goal(
        "b",
        GoalState.SUSPENDED,
        checkpoint=Checkpoint(summary="paused", saved_at=NOW),
        wake_conditions=(WakeOnGoal(A),),
    )
    waiting_on_b = goal("c", GoalState.BLOCKED, wake_conditions=(WakeOnGoal(B),))
    seed(store, blocked_on_job(), waiting_on_a, waiting_on_b)
    applied = processor.ingest(report())
    assert applied.result is not None
    assert applied.result.woken == (A, B, C)
    snap = store.snapshot()
    assert {snap.goal(g).state for g in (A, B, C)} == {GoalState.READY}
    assert snap.goal(B).checkpoint == waiting_on_a.checkpoint


def test_timer_wakes_goals_whose_time_has_come(
    store: GoalStore, processor: EventProcessor, clock: ManualClock
) -> None:
    soon = goal("a", GoalState.BLOCKED, wake_conditions=(WakeAt(NOW + timedelta(minutes=5)),))
    later = goal("b", GoalState.BLOCKED, wake_conditions=(WakeAt(NOW + timedelta(hours=1)),))
    seed(store, soon, later)
    clock.advance(timedelta(minutes=5))
    applied = processor.ingest(Timer(name="recheck", fire_at=NOW + timedelta(minutes=5)))
    assert applied.result is not None
    assert applied.result.woken == (A,)


def test_user_instruction_wakes_goals_waiting_for_one(
    store: GoalStore, processor: EventProcessor
) -> None:
    waiting = goal("a", GoalState.BLOCKED, wake_conditions=(WakeOnEvent(EventKind.USER_REQUEST),))
    seed(store, waiting)
    applied = processor.ingest(UserRequest(principal="ana", text="go ahead", objective_id=OBJ))
    assert applied.result is not None
    assert applied.result.woken == (A,)


# ----------------------------------------------------------- late callbacks

FINISHED = [GoalState.SATISFIED, GoalState.CLOSED]


def finished_with_job(state: GoalState, *jobs: JobId) -> Goal:
    return goal("a", state, allowance=held(A), outstanding_jobs=frozenset(jobs or {JOB}))


@pytest.mark.parametrize("state", FINISHED)
def test_late_callback_settles_without_reopening(
    store: GoalStore, processor: EventProcessor, state: GoalState
) -> None:
    seed(store, finished_with_job(state))
    applied = processor.ingest(report())
    assert applied.result is not None
    assert applied.result.settled == Usage(gpu_hours=2)
    assert applied.result.woken == ()
    assert "late outcome" in applied.result.notes[0]
    snap = store.snapshot()
    stored = snap.goal(A)
    assert stored.state is state
    assert stored.outstanding_jobs == frozenset()
    assert stored.allowance is None
    budget = snap.objective(OBJ).budget
    assert (budget.spent, budget.reserved) == (Usage(gpu_hours=2), Usage())


@pytest.mark.parametrize("state", FINISHED)
def test_reservation_kept_while_other_jobs_run(
    store: GoalStore, processor: EventProcessor, state: GoalState
) -> None:
    other = JobId("job_2")
    seed(store, finished_with_job(state, JOB, other))
    processor.ingest(report())
    stored = store.snapshot().goal(A)
    assert stored.outstanding_jobs == {other}
    assert stored.allowance == held(A, Usage(gpu_hours=1))

    processor.ingest(report(attempt_id=AttemptId("a/attempt-2"), job_id=other))
    snap = store.snapshot()
    assert snap.goal(A).allowance is None
    budget = snap.objective(OBJ).budget
    assert (budget.spent, budget.reserved) == (Usage(gpu_hours=4), Usage())


@pytest.mark.parametrize("state", FINISHED)
def test_late_progress_is_recorded_only(
    store: GoalStore, processor: EventProcessor, state: GoalState
) -> None:
    seed(store, finished_with_job(state))
    before = store.snapshot()
    applied = processor.ingest(report(OutcomeStatus.PROGRESS, evidence=(evidence("late"),)))
    assert applied.result is not None
    assert not applied.duplicate
    assert "recorded only" in applied.result.notes[0]
    after = store.snapshot()
    assert after.goal(A) == before.goal(A)
    assert after.objective(OBJ) == before.objective(OBJ)


def test_late_callback_still_wakes_goals_waiting_on_its_job(
    store: GoalStore, processor: EventProcessor
) -> None:
    on_this_job = goal("b", GoalState.BLOCKED, wake_conditions=(WakeOnJob(JOB),))
    on_another = goal("c", GoalState.BLOCKED, wake_conditions=(WakeOnJob(JobId("job_9")),))
    seed(store, finished_with_job(GoalState.CLOSED), on_this_job, on_another)
    applied = processor.ingest(report())
    assert applied.result is not None
    assert applied.result.woken == (B,)
    snap = store.snapshot()
    assert snap.goal(A).state is GoalState.CLOSED
    assert snap.goal(C).state is GoalState.BLOCKED


# ------------------------------------------------------------- reported usage


def test_observation_usage_is_charged_to_its_objective(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, reserved=Usage())
    raw = Observation(
        source="interpreter:intent",
        claim="user asks for a baseline",
        observed_at=NOW,
        objective_id=OBJ,
        data={"usage": {"model_tokens": 120}},
    )
    applied = processor.ingest(raw)
    assert applied.result is not None
    assert applied.result.settled == Usage(model_tokens=120)
    assert store.snapshot().objective(OBJ).budget.spent == Usage(model_tokens=120)
    assert processor.ingest(raw).duplicate
    assert store.snapshot().objective(OBJ).budget.spent == Usage(model_tokens=120)


def test_usage_charged_through_the_goals_objective(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, goal("a"), reserved=Usage())
    raw = Observation(
        source="interpreter:intent",
        claim="x",
        observed_at=NOW,
        goal_id=A,
        data={"usage": {"model_tokens": 5}},
    )
    processor.ingest(raw)
    assert store.snapshot().objective(OBJ).budget.spent == Usage(model_tokens=5)


@pytest.mark.parametrize(
    ("objective_id", "usage", "note"),
    [
        (None, {"model_tokens": 5}, "no known objective"),
        (OBJ, {"model_tokens": -1}, "malformed"),
        (OBJ, "lots", "malformed"),
    ],
)
def test_uncharged_usage_is_noted(
    store: GoalStore, processor: EventProcessor, objective_id: Any, usage: Any, note: str
) -> None:
    seed(store, reserved=Usage())
    raw = Observation(
        source="x", claim="y", observed_at=NOW, objective_id=objective_id, data={"usage": usage}
    )
    applied = processor.ingest(raw)
    assert applied.result is not None
    assert note in applied.result.notes[0]
    assert store.snapshot().objective(OBJ).budget.spent == Usage()


def paused(goal_id: str = "a", attempt: int = 1) -> Goal:
    gid = GoalId(goal_id)
    return goal(
        goal_id,
        GoalState.SUSPENDED,
        allowance=held(gid),
        wake_conditions=(WakeOnGoal(B),),
        outstanding_jobs=frozenset({JOB}),
        checkpoint=Checkpoint(
            summary="paused, interrupted by b: an outage",
            saved_at=NOW,
            data={"interrupted_by": "b", "paused_attempt": attempt},
        ),
    )


def stopped(progress: float, **overrides: Any) -> Callback:
    found = evidence("stopped", data={"progress": progress})
    return report(OutcomeStatus.CANCELLED, evidence=(found,), **overrides)


def test_a_paused_attempt_records_how_far_the_work_got(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, paused())
    processor.ingest(stopped(0.25, usage=Usage(gpu_hours=1)))
    goal_a = store.snapshot().goal(A)
    assert goal_a.state is GoalState.SUSPENDED  # its own stop does not wake it
    assert goal_a.checkpoint is not None
    assert goal_a.checkpoint.data["progress"] == 0.25
    assert goal_a.checkpoint.summary == (
        "paused, interrupted by b: an outage; 25% of the work was done"
    )
    assert goal_a.outstanding_jobs == frozenset()


def test_other_stops_leave_the_checkpoint_alone(
    store: GoalStore, processor: EventProcessor
) -> None:
    seed(store, paused(attempt=2))  # the paused attempt is the second, not this one
    processor.ingest(stopped(0.25))
    checkpoint = store.snapshot().goal(A).checkpoint
    assert checkpoint is not None
    assert "progress" not in checkpoint.data
