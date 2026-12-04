"""Every lifecycle path in the design doc's table, driven end to end.

Each step applies an event, reviews goals, asks the arbiter for a decision,
and applies it, all in one transaction, as the runtime loop will. Runs against
every store.

| Transition                 | Condition                                              |
|----------------------------|--------------------------------------------------------|
| Candidate → Ready          | The core admits the proposal.                          |
| Ready → Active             | The arbiter selects it and its allowance is reserved.  |
| Active → Suspended → Ready | More valuable work interrupts it; it resumes after.    |
| Active → Blocked → Ready   | Progress needs an external event; the job wakes it.    |
| Active → Satisfied         | Observable evidence passes the completion check.       |
| Any open state → Closed    | Cancellation, expiry, failure, or partial delivery.    |
"""

from dataclasses import dataclass
from datetime import timedelta

from impetus.arbiter.policy import RuleArbiter
from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Skill
from impetus.commitment.manager import Commitment, CommitmentManager
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import (
    CapabilityKind,
    ConclusionKind,
    DecisionAction,
    EventKind,
    OutcomeStatus,
    Proposal,
    WakeOnGoal,
    WakeOnJob,
)
from impetus.events.adapter import RawInput
from impetus.events.apply import EventProcessor
from impetus.events.sources.callback import Callback
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest
from tests.factories import NOW, OBJ, objective, proposal, seed

SKILLS = SkillRegistry(
    [
        Skill(name=n, kind=CapabilityKind.FUNCTION, description=n, estimated_cost=Usage())
        for n in ("validate", "run_explainer", "fix")
    ]
)
URGENT = ObjectiveId("obj_urgent")


@dataclass
class Loop:
    store: GoalStore
    clock: ManualClock

    def __post_init__(self) -> None:
        ids = iter(range(1, 1000))
        self.processor = EventProcessor(self.store, self.clock)
        self.arbiter = RuleArbiter(new_goal_id=lambda: GoalId(f"g{next(ids)}"))
        self.manager = CommitmentManager(max_attempts=2)

    def step(self, raw: RawInput, *proposals: Proposal) -> Commitment:
        event = self.processor.ingest(raw).event
        with self.store.transaction() as uow:
            if event.kind is EventKind.CANCELLATION:
                self.manager.cancel(uow, event)
            self.manager.review(uow, self.clock.now())
            decision = self.arbiter.decide(event, uow.snapshot(), proposals, SKILLS)
            return self.manager.apply(uow, decision, proposals)

    def state(self, goal_id: str) -> GoalState:
        return self.store.snapshot().goal(GoalId(goal_id)).state


def ask(text: str, n: int = 1) -> UserRequest:
    return UserRequest(principal="ana", text=text, objective_id=OBJ, message_id=f"m{text}{n}")


def done(
    goal_id: str,
    attempt: int = 1,
    status: OutcomeStatus = OutcomeStatus.SUCCEEDED,
    job: str | None = None,
    usage: float = 1,
) -> Callback:
    return Callback(
        goal_id=GoalId(goal_id),
        attempt_id=AttemptId(f"{goal_id}/attempt-{attempt}"),
        status=status,
        reported_at=NOW,
        job_id=None if job is None else JobId(job),
        usage=Usage(gpu_hours=usage),
    )


def queued(goal_id: str, job: str) -> Callback:
    return done(goal_id, status=OutcomeStatus.PROGRESS, job=job, usage=0)


def test_candidate_ready_active_satisfied(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    loop = Loop(store, clock)
    validate = proposal("validate runs", estimated_cost=Usage(gpu_hours=2))
    first = loop.step(ask("validate"), validate)

    assert first.decision.action is DecisionAction.DISPATCH
    assert [(t.source, t.target) for t in first.transitions] == [
        (None, GoalState.CANDIDATE),
        (GoalState.CANDIDATE, GoalState.READY),
        (GoalState.READY, GoalState.ACTIVE),
    ]
    assert first.dispatch is not None
    assert store.snapshot().objective(OBJ).budget.reserved == Usage(gpu_hours=2)

    after = loop.step(done("g1", usage=1.5))
    assert loop.state("g1") is GoalState.SATISFIED
    budget = store.snapshot().objective(OBJ).budget
    assert (budget.spent, budget.reserved) == (Usage(gpu_hours=1.5), Usage())
    assert after.decision.action is DecisionAction.DELIVER
    conclusion = store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.DELIVERED


def test_active_suspended_ready(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    with store.transaction() as uow:
        uow.save_objective(objective(id=URGENT, priority=5))
    loop = Loop(store, clock)
    loop.step(ask("report"), proposal("write the report"))
    assert loop.state("g1") is GoalState.ACTIVE

    outage = proposal("fix outage", objective_id=URGENT, required_capability="fix")
    switched = loop.step(ask("outage"), outage)
    assert switched.decision.action is DecisionAction.DISPATCH
    suspended = store.snapshot().goal(GoalId("g1"))
    assert suspended.state is GoalState.SUSPENDED
    assert suspended.checkpoint is not None
    assert suspended.wake_conditions == (WakeOnGoal(GoalId("g2")),)
    assert loop.state("g2") is GoalState.ACTIVE

    resumed = loop.step(done("g2"))
    assert loop.state("g2") is GoalState.SATISFIED
    assert resumed.decision.action is DecisionAction.DISPATCH
    assert resumed.decision.goal_id == GoalId("g1")
    assert loop.state("g1") is GoalState.ACTIVE
    assert store.snapshot().goal(GoalId("g1")).checkpoint is not None  # kept for resuming
    assert resumed.dispatch is not None
    assert resumed.dispatch.attempt_id == AttemptId("g1/attempt-2")


def test_active_blocked_ready(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    loop = Loop(store, clock)
    loop.step(
        ask("run C"),
        proposal(
            "run explainer C",
            required_capability="run_explainer",
            estimated_cost=Usage(gpu_hours=3),
        ),
    )
    waiting = loop.step(queued("g1", "cluster-17"))
    assert waiting.decision.action is DecisionAction.WAIT
    blocked = store.snapshot().goal(GoalId("g1"))
    assert blocked.state is GoalState.BLOCKED
    assert blocked.wake_conditions == (WakeOnJob(JobId("cluster-17")),)
    assert blocked.allowance is not None  # kept while the job runs

    validate = proposal("validate finished runs", unlocks=frozenset({"table"}))
    meanwhile = loop.step(ask("validate"), validate)
    assert meanwhile.decision.action is DecisionAction.DISPATCH
    assert loop.state("g2") is GoalState.ACTIVE

    loop.step(done("g1", status=OutcomeStatus.FAILED, job="cluster-17", usage=2.5))
    assert loop.state("g1") is GoalState.READY  # woken, to be tried again
    assert store.snapshot().goal(GoalId("g1")).wake_conditions == ()


def test_a_woken_goal_whose_job_succeeded_is_satisfied(
    store: GoalStore, clock: ManualClock
) -> None:
    seed(store, reserved=Usage())
    loop = Loop(store, clock)
    loop.step(
        ask("run C"),
        proposal(
            "run explainer C",
            required_capability="run_explainer",
            estimated_cost=Usage(gpu_hours=3),
        ),
    )
    loop.step(queued("g1", "cluster-17"))
    loop.step(ask("validate"), proposal("validate finished runs", unlocks=frozenset({"table"})))
    assert loop.state("g2") is GoalState.ACTIVE  # the foreground is taken

    loop.step(done("g1", job="cluster-17", usage=2.5))
    assert loop.state("g1") is GoalState.SATISFIED  # Ready -> Satisfied, never re-dispatched
    assert loop.state("g2") is GoalState.ACTIVE


def test_closed_by_cancellation(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    loop = Loop(store, clock)
    loop.step(ask("validate"), proposal("validate runs", estimated_cost=Usage(gpu_hours=2)))
    loop.step(Cancellation(principal="ana", reason="no longer needed", goal_id=GoalId("g1")))
    goal = store.snapshot().goal(GoalId("g1"))
    assert goal.state is GoalState.CLOSED
    assert goal.closure_reason is ClosureReason.CANCELLED
    assert store.snapshot().objective(OBJ).budget.reserved == Usage()


def test_closed_by_expiry(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage(), deadline=NOW + timedelta(hours=1))
    loop = Loop(store, clock)
    loop.step(ask("validate"), proposal("validate runs"))
    clock.advance(timedelta(hours=1))
    loop.step(Timer(name="deadline", fire_at=NOW + timedelta(hours=1), objective_id=OBJ))
    goal = store.snapshot().goal(GoalId("g1"))
    assert goal.closure_reason is ClosureReason.EXPIRED
    conclusion = store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.EXPIRED


def test_closed_by_failure(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    loop = Loop(store, clock)
    loop.step(ask("validate"), proposal("validate runs"))
    retry = loop.step(done("g1", 1, OutcomeStatus.FAILED))
    assert retry.decision.action is DecisionAction.CONTINUE
    assert retry.dispatch is not None
    assert retry.dispatch.attempt_id == AttemptId("g1/attempt-2")
    loop.step(done("g1", 2, OutcomeStatus.FAILED))
    goal = store.snapshot().goal(GoalId("g1"))
    assert goal.closure_reason is ClosureReason.FAILED


def test_closed_by_partial_delivery(store: GoalStore, clock: ManualClock) -> None:
    seed(store, reserved=Usage())
    loop = Loop(store, clock)
    loop.step(ask("validate"), proposal("validate runs", estimated_cost=Usage(gpu_hours=4)))
    rerun = proposal(
        "rerun explainer C", required_capability="run_explainer", estimated_cost=Usage(gpu_hours=8)
    )
    partial = loop.step(done("g1", usage=4), rerun)  # the result raises a costly correction
    assert loop.state("g1") is GoalState.SATISFIED
    assert partial.decision.action is DecisionAction.DELIVER_PARTIAL
    conclusion = store.snapshot().objective(OBJ).conclusion
    assert conclusion is not None
    assert conclusion.kind is ConclusionKind.PARTIAL
    assert conclusion.unresolved == ("rerun explainer C: over budget: 8 gpu_hours needed, 6 left",)
