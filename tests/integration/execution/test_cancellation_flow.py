"""Closing a goal stops its running job: the request commits with the
transition, is sent after commit, survives a crash, and the cancelled job's
report settles what it used."""

from datetime import timedelta

from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, attempt_id
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import OutcomeStatus
from impetus.events.apply import EventProcessor
from impetus.events.sources.callback import Callback
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.loop import Agent
from tests.factories import OBJ
from tests.integration.runtime.helpers import NO_EXECUTOR, agent, seed_objective

SLOW = JobSpec(latency=timedelta(hours=4), usage=Usage(gpu_hours=4))


def started(
    store: GoalStore, clock: ManualClock, executor: SimulatedExecutor
) -> tuple[Agent, GoalId]:
    seed_objective(store)
    a = agent(store, clock, executor)
    [step] = a.handle(UserRequest(principal="user", text="validate runs", objective_id=OBJ))
    assert step.decision is not None
    assert step.decision.goal_id is not None
    a.collect()  # acknowledged: the goal now waits on its job
    return a, step.decision.goal_id


def test_cancelling_an_objective_stops_its_running_job(
    store: GoalStore, clock: ManualClock
) -> None:
    executor = SimulatedExecutor(clock, SLOW)
    a, goal_id = started(store, clock, executor)
    attempt = attempt_id(goal_id, 1)
    clock.advance(timedelta(hours=1))

    [step] = a.handle(Cancellation(principal="user", reason="not needed", objective_id=OBJ))
    assert step.delivery is not None
    assert step.delivery.cancelled == (attempt,)
    request = store.cancel_request(attempt)
    assert request is not None
    assert request.reason == f"goal {goal_id} closed (cancelled): not needed"
    assert not request.is_pending

    [stopped] = a.collect()
    assert stopped.event.outcome is not None
    assert stopped.event.outcome.status is OutcomeStatus.CANCELLED
    snap = store.snapshot()
    goal = snap.goal(goal_id)
    assert (goal.state, goal.closure_reason) == (GoalState.CLOSED, ClosureReason.CANCELLED)
    assert goal.outstanding_jobs == frozenset()
    budget = snap.objective(OBJ).budget
    assert budget.spent == Usage(gpu_hours=1)  # what the job used before it stopped
    assert budget.reserved == Usage()


def test_a_late_result_after_cancellation_is_recorded_only(
    store: GoalStore, clock: ManualClock
) -> None:
    executor = SimulatedExecutor(clock, SLOW)
    a, goal_id = started(store, clock, executor)
    a.handle(Cancellation(principal="user", reason="stop", objective_id=OBJ))
    a.collect()
    spent = store.snapshot().objective(OBJ).budget.spent

    [late] = a.handle(
        Callback(
            goal_id=goal_id,
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=OutcomeStatus.SUCCEEDED,
            reported_at=clock.now(),
            usage=Usage(gpu_hours=4),
            external_ref="late-success",
        )
    )
    assert not late.duplicate  # recorded, as a new report
    assert store.snapshot().objective(OBJ).budget.spent == spent  # not charged again
    assert store.snapshot().goal(goal_id).state is GoalState.CLOSED


def test_a_crash_before_the_cancellation_is_sent_does_not_lose_it(
    store: GoalStore, clock: ManualClock
) -> None:
    executor = SimulatedExecutor(clock, SLOW)
    _, goal_id = started(store, clock, executor)
    attempt = attempt_id(goal_id, 1)
    # Close the goal without sending anything, as if the process died after commit.
    event = (
        EventProcessor(store, clock)
        .ingest(Cancellation(principal="user", reason="stop", objective_id=OBJ))
        .event
    )
    with store.transaction() as uow:
        CommitmentManager().cancel(uow, event)
    assert [r.attempt_id for r in store.pending_cancels()] == [attempt]

    restarted = agent(store, clock, executor)
    reconciliation, _ = restarted.start()
    assert reconciliation is not None
    assert reconciliation.delivery.cancelled == (attempt,)
    assert store.pending_cancels() == []
    assert executor.cancelled == [attempt]


def test_a_dispatch_cancelled_before_it_was_sent_is_withdrawn(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store)
    executor = SimulatedExecutor(clock, SLOW)
    quiet = agent(store, clock, NO_EXECUTOR)  # decides, but sends nothing
    [step] = quiet.handle(UserRequest(principal="user", text="validate runs", objective_id=OBJ))
    assert step.decision is not None
    goal_id = step.decision.goal_id
    assert goal_id is not None
    quiet.handle(Cancellation(principal="user", reason="changed my mind", objective_id=OBJ))

    sending = agent(store, clock, executor)
    delivery = sending.send()
    assert delivery is not None
    assert delivery.withdrawn == (attempt_id(goal_id, 1),)
    assert delivery.sent == ()
    assert executor.started == []  # never started
