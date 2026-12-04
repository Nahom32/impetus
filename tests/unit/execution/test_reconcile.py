"""After a restart, attempts are matched with the executor's job records before
anything is sent again."""

from datetime import timedelta

from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, attempt_id
from impetus.core.protocols import GoalStore
from impetus.core.records import OutcomeStatus
from impetus.events.apply import EventProcessor
from impetus.execution.dispatcher import RECONCILIATION, Dispatcher
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.execution import ExecutionStage
from tests.unit.execution.helpers import pending

A, B, C = (attempt_id(GoalId(n), 1) for n in "abc")
SPEC = JobSpec(latency=timedelta(minutes=30))


def test_a_pending_request_the_executor_already_holds_is_not_sent_again(
    store: GoalStore, clock: ManualClock
) -> None:
    [request] = pending(store, "a")
    executor = SimulatedExecutor(clock, SPEC)
    goal = store.snapshot().goal(request.goal_id)
    executor.dispatch(goal, request.allowance, request.attempt_id)  # then the process crashed

    delivery = Dispatcher(store, executor).send_pending()

    assert (delivery.sent, delivery.adopted) == ((), (A,))
    assert executor.started == [A]
    assert store.pending_dispatches() == []


def test_reconcile_sorts_sent_attempts_by_what_the_executor_knows(
    store: GoalStore, clock: ManualClock
) -> None:
    pending(store, "a", "b", "c")
    executor = SimulatedExecutor(
        clock, lambda g, _: JobSpec(latency=timedelta(hours=5 if g.id == "c" else 1))
    )
    dispatcher = Dispatcher(store, executor)
    dispatcher.send_pending()  # then the process stopped without collecting reports
    executor.forget(B)
    clock.advance(timedelta(hours=2))

    result = dispatcher.reconcile(clock.now())

    assert result.delivery.sent == result.delivery.adopted == ()
    [replayed] = result.replayed
    assert (replayed.outcome.attempt_id, replayed.outcome.status) == (A, OutcomeStatus.SUCCEEDED)
    [lost] = result.lost
    assert (lost.outcome.attempt_id, lost.outcome.status) == (B, OutcomeStatus.FAILED)
    assert lost.report_id == f"{RECONCILIATION}/{B}/lost"
    assert lost.outcome.evidence[0].claim == f"the executor has no record of attempt {B}"
    assert result.running == (C,)
    assert [r.outcome.attempt_id for r in result.reports] == [A, B]
    assert executor.started == [A, B, C]  # nothing was dispatched again


def test_reconcile_sends_what_is_pending(store: GoalStore, clock: ManualClock) -> None:
    pending(store, "a")
    executor = SimulatedExecutor(clock, SPEC)
    result = Dispatcher(store, executor).reconcile(clock.now())
    assert result.delivery.sent == (A,)
    assert result.running == (A,)


def test_attempts_with_a_recorded_result_are_left_alone(
    store: GoalStore, clock: ManualClock
) -> None:
    pending(store, "a")
    executor = SimulatedExecutor(clock, SPEC)
    execution = ExecutionStage(store, EventProcessor(store, clock), executor)
    execution.send()
    clock.advance(timedelta(hours=1))
    execution.collect()
    executor.forget(A)  # even if the executor has since lost it

    reconciliation, collected = execution.reconcile(clock.now())
    assert reconciliation.reports == ()
    assert reconciliation.running == ()
    assert collected.applied == ()


def test_the_stage_applies_replayed_and_lost_results(store: GoalStore, clock: ManualClock) -> None:
    pending(store, "a", "b")
    executor = SimulatedExecutor(clock, SPEC)
    execution = ExecutionStage(store, EventProcessor(store, clock), executor)
    execution.send()
    executor.forget(B)
    clock.advance(timedelta(hours=1))

    _, collected = execution.reconcile(clock.now())
    assert [a.duplicate for a in collected.applied] == [False, False]
    snap = store.snapshot()
    assert snap.goal(GoalId("a")).evidence[-1].claim == f"attempt {A} succeeded"
    assert [e.claim for e in snap.goal(GoalId("b")).evidence] == [
        f"the executor has no record of attempt {B}",
        f"attempt {B} failed",
    ]

    # The executor's own reports for "a" still arrive; its result is a repeat.
    late = {a.event.payload["sequence"]: a.duplicate for a in execution.collect().applied}
    assert late == {0: False, 1: True}
    again, _ = execution.reconcile(clock.now())
    assert again.reports == ()
