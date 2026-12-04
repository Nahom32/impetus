from datetime import timedelta

from impetus.core.clock import ManualClock
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import ConclusionKind, DecisionAction, EventKind, OutcomeStatus
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from tests.factories import NOW, OBJ
from tests.integration.runtime.helpers import agent, seed_objective

DEADLINE = NOW + timedelta(hours=2)
SLOW = JobSpec(latency=timedelta(hours=5))


def test_deadline_timers_prompt_reconsideration_and_expiry(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store, deadline=DEADLINE)
    executor = SimulatedExecutor(clock, SLOW)
    a = agent(store, clock, executor)
    [step] = a.handle(UserRequest(principal="user", text="validate runs", objective_id=OBJ))
    assert step.decision is not None
    goal_id = step.decision.goal_id
    assert goal_id is not None
    a.collect()  # the job is acknowledged; the goal waits on it
    assert a.tick() == []
    assert a.next_timer() == DEADLINE - timedelta(minutes=30)

    clock.advance(timedelta(minutes=90))
    [near] = a.tick()
    assert near.event.kind is EventKind.TIMER
    assert near.reason == "deadline_near timer"
    assert near.decision is not None
    assert near.decision.action is DecisionAction.WAIT
    assert a.tick() == []  # fired once

    clock.advance(timedelta(minutes=30))
    expiry, stopped = a.tick()
    assert expiry.reason == "deadline timer"
    assert expiry.delivery is not None
    assert expiry.delivery.cancelled == (f"{goal_id}/attempt-1",)  # the job is no longer wanted
    assert stopped.event.outcome is not None
    assert stopped.event.outcome.status is OutcomeStatus.CANCELLED
    assert executor.cancelled == [f"{goal_id}/attempt-1"]
    snap = store.snapshot()
    assert snap.goal(goal_id).closure_reason is ClosureReason.EXPIRED
    conclusion = snap.objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.EXPIRED
    assert a.next_timer() is None


def test_repeated_progress_is_applied_but_not_deliberated(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store)
    a = agent(
        store,
        clock,
        SimulatedExecutor(clock, JobSpec(latency=timedelta(hours=1), progress_reports=4)),
    )
    a.handle(UserRequest(principal="user", text="validate runs", objective_id=OBJ))
    [ack] = a.collect()
    assert ack.deliberated  # the job started: the goal now waits on it
    clock.advance(timedelta(minutes=15))
    [progress] = a.collect()
    assert not progress.deliberated
    assert progress.reason is None
    assert store.snapshot().goals[ack.event.goal_id].state is GoalState.BLOCKED  # type: ignore[index]
    assert len(store.decisions()) == 2
