"""Crashes anywhere between committing a decision and collecting its result
never execute an attempt twice.

Each test runs against a SQLite file and "restarts" by closing the store and
opening the file again; the simulated executor plays an external service that
outlives the agent process.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest

from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Allowance, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.records import DecisionAction, Goal
from impetus.events.apply import EventProcessor
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.execution import ExecutionStage
from impetus.store.sqlite.store import SQLiteGoalStore
from tests.factories import goal, seed
from tests.unit.commitment.helpers import chose, decision

G = GoalId("g")
FIRST, SECOND = attempt_id(G, 1), attempt_id(G, 2)
SPEC = JobSpec(latency=timedelta(minutes=30), usage=Usage(gpu_hours=1))


class Crash(BaseException):
    """The process dies; nothing after this point runs."""


@dataclass
class CrashAfterDispatch:
    """Passes the dispatch to the executor, then kills the process before it is marked sent."""

    executor: SimulatedExecutor

    def dispatch(self, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> None:
        self.executor.dispatch(goal, allowance, attempt_id)
        raise Crash

    def __getattr__(self, name: str) -> object:
        return getattr(self.executor, name)


class Agent:
    """One run of the agent process over a SQLite file."""

    def __init__(self, path: Path, clock: ManualClock, executor: object) -> None:
        self.clock = clock
        self.store = SQLiteGoalStore(path, clock=clock)
        self.execution = ExecutionStage(
            self.store,
            EventProcessor(self.store, clock),
            executor,  # type: ignore[arg-type]
        )

    def decide_to_dispatch(self) -> None:
        with self.store.transaction() as uow:
            CommitmentManager().apply(uow, decision(DecisionAction.DISPATCH, G, chose(G)))

    def review(self) -> None:
        with self.store.transaction() as uow:
            CommitmentManager().review(uow, self.clock.now())

    def continue_goal(self) -> None:
        with self.store.transaction() as uow:
            CommitmentManager().apply(
                uow, decision(DecisionAction.CONTINUE, G, chose(G), decision_id="dec_2")
            )

    def goal(self) -> Goal:
        return self.store.snapshot().goal(G)

    def stop(self) -> None:
        self.store.close()


@pytest.fixture
def db(tmp_path: Path, clock: ManualClock) -> Path:
    path = tmp_path / "impetus.db"
    store = SQLiteGoalStore(path, clock=clock)
    seed(store, goal("g", GoalState.READY), reserved=Usage())
    store.close()
    return path


@pytest.fixture
def start(db: Path, clock: ManualClock) -> Iterator[Callable[[object], Agent]]:
    """Start the agent process; every process still running is stopped at teardown."""
    agents: list[Agent] = []

    def run(executor: object) -> Agent:
        agents.append(Agent(db, clock, executor))
        return agents[-1]

    yield run
    for agent in agents:
        agent.stop()


@pytest.fixture
def executor(clock: ManualClock) -> SimulatedExecutor:
    return SimulatedExecutor(clock, SPEC)


def finish(agent: Agent) -> None:
    agent.clock.advance(timedelta(hours=1))
    agent.execution.collect()
    agent.review()


def test_crash_after_commit_before_dispatch(
    start: Callable[[object], Agent], clock: ManualClock, executor: SimulatedExecutor
) -> None:
    first = start(executor)
    first.decide_to_dispatch()
    first.stop()  # crashed before sending anything
    assert executor.started == []

    second = start(executor)
    reconciliation, _ = second.execution.reconcile(clock.now())
    assert reconciliation.delivery.sent == (FIRST,)
    finish(second)
    assert second.goal().state is GoalState.SATISFIED
    assert executor.started == [FIRST]


def test_crash_after_dispatch_before_it_is_marked_sent(
    start: Callable[[object], Agent], clock: ManualClock, executor: SimulatedExecutor
) -> None:
    first = start(CrashAfterDispatch(executor))
    first.decide_to_dispatch()
    with pytest.raises(Crash):
        first.execution.send()
    first.stop()
    assert executor.started == [FIRST]

    second = start(executor)
    assert [r.attempt_id for r in second.store.pending_dispatches()] == [FIRST]
    reconciliation, _ = second.execution.reconcile(clock.now())
    assert (reconciliation.delivery.sent, reconciliation.delivery.adopted) == ((), (FIRST,))
    finish(second)
    assert second.goal().state is GoalState.SATISFIED
    assert executor.started == [FIRST]


def test_crash_before_the_result_is_collected(
    start: Callable[[object], Agent], clock: ManualClock, executor: SimulatedExecutor
) -> None:
    first = start(executor)
    first.decide_to_dispatch()
    first.execution.send()
    first.execution.collect()
    clock.advance(timedelta(hours=1))  # the job finishes while the agent is down
    first.stop()

    second = start(executor)
    reconciliation, _ = second.execution.reconcile(clock.now())
    assert [r.outcome.attempt_id for r in reconciliation.replayed] == [FIRST]
    second.review()
    assert second.goal().state is GoalState.SATISFIED
    assert second.store.pending_dispatches() == []
    assert all(a.duplicate for a in second.execution.collect().applied)
    assert second.store.snapshot().objective(second.goal().objective_id).budget.spent == Usage(
        gpu_hours=1
    )
    assert executor.started == [FIRST]


def test_repeated_restarts_still_execute_once(
    start: Callable[[object], Agent], clock: ManualClock, executor: SimulatedExecutor
) -> None:
    agent = start(executor)
    agent.decide_to_dispatch()
    agent.stop()
    for _ in range(3):
        agent = start(executor)
        agent.execution.reconcile(clock.now())
        agent.execution.send()
        agent.stop()
    agent = start(executor)
    agent.execution.reconcile(clock.now())
    finish(agent)
    assert agent.goal().state is GoalState.SATISFIED
    assert executor.started == [FIRST]


def test_a_lost_job_is_retried_as_a_new_attempt_not_a_duplicate(
    start: Callable[[object], Agent], clock: ManualClock, executor: SimulatedExecutor
) -> None:
    first = start(executor)
    first.decide_to_dispatch()
    first.execution.send()
    first.stop()
    executor.forget(FIRST)  # the executor lost the job while the agent was down

    second = start(executor)
    reconciliation, _ = second.execution.reconcile(clock.now())
    assert [r.outcome.attempt_id for r in reconciliation.lost] == [FIRST]
    second.review()
    assert second.goal().state is GoalState.ACTIVE  # one failed attempt of three

    second.continue_goal()
    second.execution.send()
    finish(second)
    assert second.goal().state is GoalState.SATISFIED
    assert executor.started == [FIRST, SECOND]
