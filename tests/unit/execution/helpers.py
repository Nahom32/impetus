"""Builders for execution tests."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import AttemptId, DecisionId, EventId, GoalId, JobId, attempt_id
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import Decision, DecisionAction, DispatchRequest, Goal
from impetus.execution.executor import JobRecord, JobStatus, Report
from tests.factories import HELD, NOW, OBJ, goal, held, seed


def pending(store: GoalStore, *names: str, amount: Usage = HELD) -> list[DispatchRequest]:
    """Seed one goal per name, each with its first attempt requested.

    Each goal holds an allowance of ``amount``.

    The first goal is Active; the others are Blocked, as if set aside after
    their requests were written.
    """
    states = [GoalState.ACTIVE] + [GoalState.BLOCKED] * (len(names) - 1)
    goals = [
        goal(n, state, allowance=held(GoalId(n), amount), attempts=1)
        for n, state in zip(names, states, strict=True)
    ]
    # Blocked goals pass through Active on the way, so they go first.
    reserved = Usage({r: v * len(goals) for r, v in amount})
    budget = Budget(limit=reserved + Usage(gpu_hours=10), reserved=reserved)
    seed(store, *reversed(goals), reserved=reserved, budget=budget)
    requests = []
    with store.transaction() as uow:
        for g in goals:
            decision = Decision(
                id=DecisionId(f"dec_{g.id}"),
                trigger=EventId("evt_1"),
                action=DecisionAction.DISPATCH,
                rationale="test",
                decided_at=NOW,
                budgets={},
                goal_id=g.id,
                objective_id=OBJ,
            )
            uow.record_decision(decision)
            request = DispatchRequest(
                attempt_id=attempt_id(g.id, 1),
                goal_id=g.id,
                decision_id=decision.id,
                allowance=held(g.id, amount),
                requested_at=NOW,
            )
            uow.enqueue_dispatch(request)
            requests.append(request)
    return requests


@dataclass
class RecordingExecutor:
    """Records dispatches; refuses goals named in ``refuse``."""

    refuse: set[GoalId] = field(default_factory=set)
    calls: list[tuple[GoalId, Allowance, AttemptId]] = field(default_factory=list)
    jobs: dict[AttemptId, JobRecord] = field(default_factory=dict)

    def dispatch(self, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> None:
        if goal.id in self.refuse:
            raise ConnectionError("executor unavailable")
        self.calls.append((goal.id, allowance, attempt_id))
        self.jobs.setdefault(
            attempt_id,
            JobRecord(
                attempt_id=attempt_id,
                goal_id=goal.id,
                job_id=JobId(f"job-{len(self.jobs) + 1}"),
                status=JobStatus.QUEUED,
                submitted_at=NOW,
            ),
        )

    def job(self, attempt_id: AttemptId) -> JobRecord | None:
        return self.jobs.get(attempt_id)

    def reports(self) -> Sequence[Report]:
        return ()
