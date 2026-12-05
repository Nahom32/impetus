"""Foreground work through the whole loop: interrupted, paused, and resumed.

The agent is implementing something (four hours of its own work) when a more
important objective asks for a triage. It pauses the implementation, triages,
and then resumes the implementation from where it stopped, doing only the
work that remained.
"""

from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta

from impetus.arbiter.policy import RuleArbiter
from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import Event, Goal, Objective, Proposal
from impetus.core.snapshot import Snapshot
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.motives.registry import MotiveRegistry
from impetus.runtime.loop import Agent
from tests.factories import OBJ
from tests.integration.runtime.helpers import Requests, seed_objective
from tests.unit.arbiter.helpers import registry, skill

URGENT = ObjectiveId("obj_urgent")
LATENCY = {"implement": timedelta(hours=4), "triage": timedelta(minutes=30)}


def work(goal: Goal, attempt: object) -> JobSpec:
    hours = LATENCY[goal.target_outcome].total_seconds() / 3600
    return JobSpec(latency=LATENCY[goal.target_outcome], usage=Usage(gpu_hours=hours))


def ask(text: str, objective: ObjectiveId) -> UserRequest:
    return UserRequest(principal="user", text=text, objective_id=objective, message_id=text)


def goal_for(store: GoalStore, outcome: str) -> GoalId:
    [found] = [g.id for g in store.snapshot().goals.values() if g.target_outcome == outcome]
    return found


def test_foreground_work_is_paused_for_more_important_work_and_resumed(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store)
    seed_objective(store, id=URGENT, priority=3)
    executor = SimulatedExecutor(clock, work)
    agent = Agent(
        store,
        clock,
        motives=MotiveRegistry([Requests()]),
        capabilities=registry(skill("validate", foreground=True)),
        arbiter=RuleArbiter(),
        commitment=CommitmentManager(foreground=lambda capability: True),
        executor=executor,
    )
    start = clock.now()

    agent.handle(ask("implement", OBJ))
    agent.collect()  # the job's acknowledgement
    implement = goal_for(store, "implement")
    # the agent is doing it, so it holds the foreground rather than waiting on it
    assert store.snapshot().goal(implement).state is GoalState.ACTIVE

    clock.advance(timedelta(hours=1))
    agent.handle(ask("triage", URGENT))
    triage = goal_for(store, "triage")
    agent.collect()  # the paused attempt's report, and the triage's acknowledgement
    paused = store.snapshot().goal(implement)
    assert paused.state is GoalState.SUSPENDED
    assert paused.checkpoint is not None
    assert paused.checkpoint.data["progress"] == 0.25
    assert store.snapshot().goal(triage).state is GoalState.ACTIVE
    assert executor.cancelled == [f"{implement}/attempt-1"]

    clock.advance(timedelta(minutes=30))
    agent.collect()  # the triage is done; the implementation resumes
    assert store.snapshot().goal(triage).state is GoalState.SATISFIED
    assert store.snapshot().goal(implement).state is GoalState.ACTIVE
    assert executor.started == [
        f"{implement}/attempt-1",
        f"{triage}/attempt-1",
        f"{implement}/attempt-2",
    ]

    clock.advance(timedelta(hours=2, minutes=59))
    agent.collect()
    assert store.snapshot().goal(implement).state is GoalState.ACTIVE  # three hours remained
    clock.advance(timedelta(minutes=1))
    agent.collect()
    done = store.snapshot()
    assert done.goal(implement).state is GoalState.SATISFIED
    assert clock.now() - start == timedelta(hours=4, minutes=30)
    # one hour before the pause, three after it: the four hours of work, once
    assert done.objective(OBJ).budget.spent == Usage(gpu_hours=4)


class DoneWhenAllSatisfied:
    """Deliver an objective once it has work and all of it is done."""

    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        goals = snapshot.goals_for(objective.id)
        if goals and all(g.state is GoalState.SATISFIED for g in goals):
            return "all done"
        return None


def test_delivering_one_objective_resumes_the_others_paused_work_at_once(
    store: GoalStore, clock: ManualClock
) -> None:
    seed_objective(store)
    seed_objective(store, id=URGENT, priority=3)
    executor = SimulatedExecutor(clock, work)
    agent = Agent(
        store,
        clock,
        motives=MotiveRegistry([Requests()]),
        capabilities=registry(skill("validate", foreground=True)),
        arbiter=RuleArbiter(delivery=DoneWhenAllSatisfied()),
        commitment=CommitmentManager(foreground=lambda capability: True),
        executor=executor,
    )
    agent.handle(ask("implement", OBJ))
    agent.collect()
    clock.advance(timedelta(hours=1))
    agent.handle(ask("triage", URGENT))
    agent.collect()
    implement = goal_for(store, "implement")

    clock.advance(timedelta(minutes=30))
    [*_, done] = agent.collect()  # the triage finishes: the urgent objective is delivered
    assert store.snapshot().objective(URGENT).conclusion is not None
    # ...and the paused implementation resumes in the same step, not at some later event
    assert store.snapshot().goal(implement).state is GoalState.ACTIVE
    assert executor.started[-1] == f"{implement}/attempt-2"
    assert [d.action.value for d in done.decisions] == ["deliver", "dispatch"]


class Capable(Requests):
    """Proposes what a request says, needing the capability of the same name."""

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        made = super().propose(event, snapshot)
        return [replace(p, required_capability=p.target_outcome) for p in made]


def test_an_external_job_starts_alongside_foreground_work_without_pausing_it(
    store: GoalStore, clock: ManualClock
) -> None:
    from impetus.core.records import WakeOnAttempt

    LATENCY["review"] = timedelta(hours=1)
    seed_objective(store)
    seed_objective(store, id=URGENT)  # the same priority: nothing to switch for
    executor = SimulatedExecutor(clock, work)
    agent = Agent(
        store,
        clock,
        motives=MotiveRegistry([Capable()]),
        capabilities=registry(skill("implement", foreground=True), skill("review")),
        arbiter=RuleArbiter(),
        commitment=CommitmentManager(foreground=lambda capability: capability == "implement"),
        executor=executor,
    )
    agent.handle(ask("implement", OBJ))
    agent.collect()
    implement = goal_for(store, "implement")

    clock.advance(timedelta(hours=1))
    [step] = agent.handle(ask("review", URGENT))
    review = goal_for(store, "review")
    [decision] = step.decisions
    assert decision.goal_id == review
    assert "alongside 'implement': it does not need the agent" in decision.rationale
    started = store.snapshot()
    # the implementation keeps the agent; the review waits on its attempt, never active
    assert started.goal(implement).state is GoalState.ACTIVE
    assert started.goal(review).state is GoalState.BLOCKED
    assert WakeOnAttempt(f"{review}/attempt-1") in started.goal(review).wake_conditions  # type: ignore[arg-type]
    assert executor.cancelled == []

    agent.collect()  # the review's job starts
    clock.advance(timedelta(hours=1))
    agent.collect()  # the review is done; the implementation never stopped
    done = store.snapshot()
    assert done.goal(review).state is GoalState.SATISFIED
    assert done.goal(implement).state is GoalState.ACTIVE
    assert executor.started == [f"{implement}/attempt-1", f"{review}/attempt-1"]
    del LATENCY["review"]


def test_work_that_finished_is_known_before_a_timer_at_the_same_moment(
    store: GoalStore, clock: ManualClock
) -> None:
    """A deadline-near timer due as foreground work finishes must not pause
    work that is in fact done: reports are taken before timers fire."""
    from impetus.core.records import EventKind

    seed_objective(store)
    # a second objective whose deadline-near timer falls as the implementation ends
    seed_objective(store, id=URGENT, deadline=clock.now() + timedelta(hours=4, minutes=30))
    executor = SimulatedExecutor(clock, work)
    agent = Agent(
        store,
        clock,
        motives=MotiveRegistry([Capable()]),
        capabilities=registry(skill("implement", foreground=True)),
        arbiter=RuleArbiter(),
        commitment=CommitmentManager(foreground=lambda capability: True),
        executor=executor,
    )
    agent.handle(ask("implement", OBJ))
    agent.collect()
    implement = goal_for(store, "implement")
    clock.advance(timedelta(hours=4))  # the implementation ends as the timer falls due
    steps = agent.tick()
    kinds = [s.event.kind for s in steps]
    assert kinds.index(EventKind.OUTCOME) < kinds.index(EventKind.TIMER)
    assert store.snapshot().goal(implement).state is GoalState.SATISFIED
    assert executor.cancelled == []
