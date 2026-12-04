"""The design doc's worked example, end to end: a configured agent with the
research pack and a simulated cluster.

| Event                                         | Decision                                   |
|-----------------------------------------------|--------------------------------------------|
| Two runs finish and a third is queued         | validate while waiting; wake on the job    |
| The results use incompatible splits           | propose a correction citing the split IDs  |
| A search finds a fourth explainer             | defer it                                   |
| The third run completes                       | recheck the comparison                     |
| A corrective rerun exceeds the allowance      | deliver the comparable subset, name the    |
|                                               | excluded result and the cost to resolve it |
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import ConclusionKind, Decision, DecisionAction, Goal, WakeOnJob
from impetus.core.snapshot import Snapshot
from impetus.events.sources.observation import Observation
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.build import Runtime, build
from impetus.runtime.config import parse
from impetus.runtime.runner import Runner
from tests.factories import NOW, OBJ

RUN = Usage(gpu_hours=3)


def script(split_b: str) -> Callable[[Goal, AttemptId], JobSpec]:
    """How the simulated cluster handles each kind of work."""

    def spec(goal: Goal, _: AttemptId) -> JobSpec:
        outcome = goal.target_outcome
        if outcome.startswith("run explainer "):
            name = outcome.removeprefix("run explainer ")
            split = split_b if name == "B" else "split-1"
            return JobSpec(
                latency=timedelta(minutes=240 if name == "C" else 60),
                usage=RUN,
                claim=f"explainer {name} finished",
                data={"eval_split": split, "fidelity": 0.8},
                artifacts=(f"runs/{name}.json",),
            )
        if outcome == "reconcile eval_split across results":
            return JobSpec(
                latency=timedelta(minutes=30),
                claim="run B used split-2; it must be rerun on split-1",
                data={"rerun": "B", "eval_split": "split-1"},
            )
        return JobSpec(latency=timedelta(minutes=30), claim=f"{outcome}: done")

    return spec


@dataclass
class Scenario:
    runtime: Runtime
    executor: SimulatedExecutor
    runner: Runner

    @property
    def store(self) -> GoalStore:
        return self.runtime.store

    def by_outcome(self, outcome: str) -> Goal:
        [found] = [g for g in self.store.snapshot().goals.values() if g.target_outcome == outcome]
        return found

    def decision_for(self, outcome: str, action: DecisionAction) -> tuple[Decision, Snapshot]:
        for decision in self.store.decisions():
            if decision.action is not action or decision.goal_id is None:
                continue
            goal = self.store.snapshot().goals.get(decision.goal_id)
            if goal is not None and goal.target_outcome == outcome:
                assert decision.snapshot_id is not None
                seen = self.store.load_snapshot(decision.snapshot_id)
                assert seen is not None
                return decision, seen
        raise AssertionError(f"no {action} decision for {outcome!r}")


def start(store: GoalStore, clock: ManualClock, split_b: str) -> Scenario:
    config = parse(
        {
            "objectives": [
                {
                    "id": OBJ,
                    "outcome": "compare temporal graph explainers A, B and C",
                    "principal": "alice",
                    "scope": "the three named explainers on the agreed benchmark",
                    "budget": {"gpu_hours": 10},
                }
            ],
            "domain": {"pack": "impetus.domains.research"},
        }
    )
    executor = SimulatedExecutor(clock, script(split_b), name="cluster")
    runtime = build(config, store=store, clock=clock, executor=executor)
    return Scenario(runtime, executor, Runner(runtime))


def play(s: Scenario, clock: ManualClock) -> None:
    s.runner.feed(
        [UserRequest(principal="alice", text="compare explainers A, B and C", objective_id=OBJ)]
    )
    s.runner.run_until_idle(timedelta(minutes=70))  # A and B finish; C is still queued
    s.runner.feed(
        [
            Observation(
                source="paper_search",
                claim="a 2026 survey reports explainer D",
                observed_at=clock.now(),
                data={"explainer": "D"},
                objective_id=OBJ,
            )
        ]
    )
    assert s.runner.run_until_idle(timedelta(days=1))


def test_the_worked_example_ends_in_partial_delivery(store: GoalStore, clock: ManualClock) -> None:
    s = start(store, clock, split_b="split-2")
    play(s, clock)

    # Two runs finish and a third is queued: validate while waiting, wake on the job.
    _, seen = s.decision_for("validate finished runs", DecisionAction.DISPATCH)
    [run_c] = [g for g in seen.goals.values() if g.target_outcome == "run explainer C"]
    assert run_c.state is GoalState.BLOCKED
    assert run_c.wake_conditions[0] == WakeOnJob(next(iter(run_c.outstanding_jobs)))
    assert s.by_outcome("validate finished runs").state is GoalState.SATISFIED

    # Incompatible splits: a correction under the same objective, citing both split IDs.
    reconcile = s.by_outcome("reconcile eval_split across results")
    assert reconcile.objective_id == OBJ
    assert reconcile.evidence[0].refs == ("split-1", "split-2")
    assert reconcile.state is GoalState.SATISFIED

    # A fourth explainer: deferred, never run.
    deferred = [
        a
        for d in s.store.decisions()
        for a in d.alternatives
        if a.reason.startswith("extend_comparison needs user_approval")
    ]
    assert deferred
    assert not any(a.eligible for a in deferred)
    assert not any("explainer D" in g.target_outcome for g in s.store.snapshot().goals.values())

    # The third run completes: the comparison is rechecked with every result.
    assert s.by_outcome("recheck the comparison").state is GoalState.SATISFIED

    # The corrective rerun exceeds the allowance: deliver what is comparable.
    snap = s.store.snapshot()
    conclusion = snap.objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.PARTIAL
    [unresolved] = conclusion.unresolved
    assert unresolved.startswith("rerun explainer B on split-1: over budget: 3 gpu_hours needed")
    budget = snap.objective(OBJ).budget
    assert budget.spent == Usage(gpu_hours=9)
    assert budget.spent.fits_within(budget.limit)
    assert sorted(s.executor.started) == sorted(set(s.executor.started))  # nothing ran twice


def test_with_agreeing_splits_the_comparison_is_delivered(
    store: GoalStore, clock: ManualClock
) -> None:
    s = start(store, clock, split_b="split-1")
    play(s, clock)

    conclusion = s.store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.DELIVERED
    assert conclusion.note == (
        f"{OBJ} is ready to deliver: explainers A, B, C all have results on split-1"
        " and the comparison was rechecked"
    )
    outcomes = {g.target_outcome for g in s.store.snapshot().goals.values()}
    assert "reconcile eval_split across results" not in outcomes
    assert not any("explainer D" in o for o in outcomes)
    assert clock.now() > NOW
