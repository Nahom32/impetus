from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import ConclusionKind, DecisionAction, EventKind
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import SimulatedExecutor
from tests.factories import OBJ
from tests.integration.runtime.helpers import SPEC, agent, seed_objective


def ask(text: str = "validate runs", message_id: str = "m1") -> UserRequest:
    return UserRequest(principal="user", text=text, objective_id=OBJ, message_id=message_id)


def test_a_request_is_carried_through_to_delivery(store: GoalStore, clock: ManualClock) -> None:
    seed_objective(store)
    executor = SimulatedExecutor(clock, SPEC)
    a = agent(store, clock, executor)

    [step] = a.handle(ask())
    assert step.reason == "user_request event"
    assert step.decision is not None
    assert step.decision.action is DecisionAction.DISPATCH
    assert step.delivery is not None
    goal_id = step.decision.goal_id
    assert goal_id is not None
    assert step.delivery.sent == (f"{goal_id}/attempt-1",)
    assert step.decision.snapshot_id is not None  # recorded for the trace
    assert executor.started == [f"{goal_id}/attempt-1"]

    # The job's acknowledgement frees the foreground: the goal blocks on it.
    [ack] = a.collect()
    assert ack.event.kind is EventKind.OUTCOME
    assert ack.decision is not None
    assert ack.decision.action is DecisionAction.WAIT
    assert store.snapshot().goal(goal_id).state is GoalState.BLOCKED

    # The result wakes the goal, which turns out to be done; then the objective is delivered.
    clock.advance(timedelta(minutes=30))
    [result] = a.collect()
    assert [d.action for d in result.decisions] == [DecisionAction.DISPATCH, DecisionAction.DELIVER]
    snap = store.snapshot()
    assert snap.goal(goal_id).state is GoalState.SATISFIED
    conclusion = snap.objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.DELIVERED
    assert snap.objective(OBJ).budget.spent == Usage(gpu_hours=1)
    assert executor.started == [f"{goal_id}/attempt-1"]


def test_one_transaction_per_event_and_proposals_reach_the_commitment_manager(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store)
    a = agent(store, clock)
    a.handle(ask("validate runs", "m1"))
    [step] = a.handle(ask("search papers", "m2"))  # ranked against the active goal
    assert step.decision is not None
    assert step.decision.action is DecisionAction.CONTINUE
    # The proposal that lost was still adopted, as a Ready goal.
    ready = [g for g in store.snapshot().goals.values() if g.state is GoalState.READY]
    assert [g.target_outcome for g in ready] == ["search papers"]
    assert len(store.decisions()) == 2


def test_a_repeated_input_is_not_deliberated_again(store: GoalStore, clock: ManualClock) -> None:
    seed_objective(store)
    a = agent(store, clock)
    a.handle(ask())
    [again] = a.handle(ask())
    assert again.duplicate
    assert not again.deliberated
    assert len(store.decisions()) == 1


def test_a_cancellation_closes_the_objective_before_deciding(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store)
    a = agent(store, clock)
    a.handle(ask())
    [step] = a.handle(Cancellation(principal="user", reason="no longer needed", objective_id=OBJ))
    assert step.transitions[0].target is GoalState.CLOSED
    conclusion = store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.CANCELLED


def test_startup_reconciles_before_new_inputs(store: GoalStore, clock: ManualClock) -> None:
    seed_objective(store)
    executor = SimulatedExecutor(clock, SPEC)
    first = agent(store, clock, executor)
    [step] = first.handle(ask())
    assert step.decision is not None
    goal_id = step.decision.goal_id
    clock.advance(timedelta(hours=1))  # the job finishes while the agent is down

    restarted = agent(store, clock, executor)
    reconciliation, steps = restarted.start()
    assert reconciliation is not None
    assert [r.outcome.attempt_id for r in reconciliation.replayed] == [f"{goal_id}/attempt-1"]
    assert steps[-1].decision is not None
    assert steps[-1].decision.action is DecisionAction.DELIVER
    assert executor.started == [f"{goal_id}/attempt-1"]


def test_without_an_executor_nothing_is_sent(store: GoalStore, clock: ManualClock) -> None:
    seed_objective(store)
    a = agent(store, clock)
    a._execution = None
    assert a.start() == (None, [])
    [step] = a.handle(ask())
    assert step.delivery is None
    assert a.collect() == []
    assert store.pending_dispatches()  # waiting for an executor
