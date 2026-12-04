"""A support ticket end to end, on the same core as the research pack.

The support pack brings only motives, skills, and checks; the arbiter,
lifecycle, store, and accounting are the ones research uses, unchanged.
"""

from datetime import timedelta
from typing import Any

from impetus.arbiter.policy import RuleArbiter
from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import ConclusionKind, DecisionAction, Goal, WakeOnJob
from impetus.events.sources.observation import Observation
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.build import Runtime, build
from impetus.runtime.config import parse
from impetus.runtime.runner import Runner
from impetus.store.memory import MemoryGoalStore

TICKET = ObjectiveId("obj_ticket")
LOGS = "request diagnostic logs"


def helpdesk(conclusive: bool) -> Any:
    def spec(goal: Goal, _: AttemptId) -> JobSpec:
        outcome = goal.target_outcome
        if outcome == LOGS:
            return JobSpec(
                latency=timedelta(hours=3),
                usage=Usage(credits=1),
                claim="the customer sent the upload logs",
                data={"logs": "logs/upload.log"},
            )
        if outcome == "search known issues":
            return JobSpec(
                latency=timedelta(minutes=10),
                usage=Usage(credits=1),
                claim="matches KB-17",
                data={"known_issue": "KB-17", "workaround": "split uploads"},
            )
        if outcome == "diagnose the problem from the logs":
            data: dict[str, object] = (
                {"fix": "upgrade to 2.4"} if conclusive else {"reproduce": True}
            )
            return JobSpec(
                latency=timedelta(hours=1), usage=Usage(credits=4), claim="diagnosed", data=data
            )
        return JobSpec(
            latency=timedelta(minutes=15), usage=Usage(credits=1), claim=f"{outcome}: done"
        )

    return spec


def start(
    store: GoalStore, clock: ManualClock, *, conclusive: bool = True
) -> tuple[Runtime, Runner]:
    config = parse(
        {
            "objectives": [
                {
                    "id": TICKET,
                    "outcome": "resolve ticket T-1",
                    "principal": "customer",
                    "budget": {"credits": 20},
                }
            ],
            "domain": {"pack": "impetus.domains.support"},
        }
    )
    executor = SimulatedExecutor(clock, helpdesk(conclusive), name="helpdesk")
    runtime = build(config, store=store, clock=clock, executor=executor)
    runner = Runner(runtime)
    runner.feed(
        [UserRequest(principal="customer", text="uploads crash on 2.3", objective_id=TICKET)]
    )
    return runtime, runner


def by_outcome(store: GoalStore, outcome: str) -> Goal:
    [goal] = [g for g in store.snapshot().goals.values() if g.target_outcome == outcome]
    return goal


def test_a_workaround_goes_out_while_waiting_for_logs_then_the_fix(
    store: GoalStore, clock: ManualClock
) -> None:
    _, runner = start(store, clock)
    assert runner.run_until_idle(timedelta(days=1))

    workaround = by_outcome(store, "send the workaround for KB-17")
    [dispatched] = [
        d
        for d in store.decisions()
        if d.action is DecisionAction.DISPATCH and d.goal_id == workaround.id
    ]
    assert dispatched.snapshot_id is not None
    seen = store.load_snapshot(dispatched.snapshot_id)
    assert seen is not None
    [waiting] = [g for g in seen.goals.values() if g.target_outcome == LOGS]
    assert waiting.state is GoalState.BLOCKED  # waiting for the customer's logs
    assert isinstance(waiting.wake_conditions[0], WakeOnJob)

    snap = store.snapshot()
    conclusion = snap.objective(TICKET).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.DELIVERED
    assert (
        conclusion.note
        == f"{TICKET} is ready to deliver: the customer has the fix (upgrade to 2.4)"
    )
    assert snap.objective(TICKET).budget.spent == Usage(credits=8)


def test_an_unaffordable_reproduction_ends_in_partial_resolution(
    store: GoalStore, clock: ManualClock
) -> None:
    _, runner = start(store, clock, conclusive=False)
    runner.feed(
        [
            Observation(
                source="helpdesk",
                claim="the customer asks for dark mode",
                observed_at=clock.now(),
                data={"feature": "dark mode"},
                objective_id=TICKET,
            )
        ]
    )
    assert runner.run_until_idle(timedelta(days=1))

    conclusion = store.snapshot().objective(TICKET).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.PARTIAL
    assert conclusion.unresolved == (
        "reproduce the problem in a sandbox: over budget: 15 credits needed, 13 left",
    )
    deferred = [
        a.reason
        for d in store.decisions()
        for a in d.alternatives
        if a.reason.startswith("file_feature_request needs product_approval")
    ]
    assert deferred


def test_both_packs_run_on_the_same_core_components(clock: ManualClock) -> None:
    components = []
    for pack in ("impetus.domains.research", "impetus.domains.support"):
        runtime = build(parse({"domain": {"pack": pack}}), store=MemoryGoalStore(), clock=clock)
        agent = runtime.agent
        components.append((type(agent._arbiter), type(agent._commitment), type(runtime.store)))
    assert components[0] == components[1] == (RuleArbiter, CommitmentManager, MemoryGoalStore)
