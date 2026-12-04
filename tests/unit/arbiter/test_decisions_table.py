"""Table-driven decisions through the whole arbiter: every ranking tier and the
hysteresis rule, plus decisions from the design doc's worked example."""

from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from impetus.arbiter.policy import RuleArbiter
from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import DecisionId, EventId, GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    DecisionAction,
    Event,
    EventKind,
    Goal,
    Objective,
    Proposal,
    Provenance,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, OBJ, goal, objective, proposal
from tests.unit.arbiter.helpers import registry, skill

URGENT = ObjectiveId("obj_urgent")
TABLE = "comparison table"
SKILLS = registry(skill("validate"), skill("search"), skill("run_explainer"))
TRIGGER = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    objective_id=OBJ,
    payload={"claim": "x"},
)


def objectives(deadline_in: float | None = None) -> tuple[Objective, ...]:
    deadline = None if deadline_in is None else NOW + timedelta(minutes=deadline_in)
    budget = Budget(limit=Usage(gpu_hours=10))
    return (
        objective(budget=budget, deadline=deadline),
        objective(id=URGENT, priority=5, budget=budget),
    )


def running(outcome: str = "write the report", *, jobs: bool = False, unlocks: int = 0) -> Goal:
    gid = GoalId("cur")
    return goal(
        "cur",
        GoalState.ACTIVE,
        target_outcome=outcome,
        allowance=Allowance(goal_id=gid, amount=Usage(gpu_hours=1)),
        outstanding_jobs=frozenset({JobId("job_cur")}) if jobs else frozenset(),
        unlocks=frozenset(f"d{i}" for i in range(unlocks)),
    )


def p(
    outcome: str,
    *,
    priority_obj: bool = False,
    unlocks: int = 0,
    cost: float = 1,
    minutes: float = 0,
    capability: str = "validate",
) -> Proposal:
    return proposal(
        outcome,
        objective_id=URGENT if priority_obj else OBJ,
        unlocks=frozenset(f"d{i}" for i in range(unlocks)),
        estimated_cost=Usage(gpu_hours=cost, minutes=minutes),
        required_capability=capability,
    )


@dataclass(frozen=True)
class Row:
    proposals: tuple[Proposal, ...]
    action: DecisionAction
    chosen: str
    """The selected outcome: "cur" for the active goal."""
    active: Goal | None = None
    deadline_in: float | None = None
    goals: tuple[Goal, ...] = field(default_factory=tuple)


ROWS = {
    # ranking tiers, nothing active
    "priority": Row(
        (p("tidy logs", unlocks=3), p("fix outage", priority_obj=True)),
        DecisionAction.DISPATCH,
        "fix outage",
    ),
    "time-critical threat": Row(
        (p("tidy logs", unlocks=3), p("validate runs", minutes=45)),
        DecisionAction.DISPATCH,
        "validate runs",
        deadline_in=60,
    ),
    "deliverables unlocked": Row(
        (p("tidy logs"), p("validate runs", unlocks=1)), DecisionAction.DISPATCH, "validate runs"
    ),
    "cost tie-break": Row(
        (p("rerun big", cost=5), p("rerun small", cost=1)), DecisionAction.DISPATCH, "rerun small"
    ),
    # hysteresis, with an active goal
    "keep: equal standing": Row(
        (p("tidy logs"),), DecisionAction.CONTINUE, "cur", active=running()
    ),
    "keep: cheaper is not enough": Row(
        (p("tidy logs", cost=0.1),), DecisionAction.CONTINUE, "cur", active=running()
    ),
    "keep: one more deliverable is not enough": Row(
        (p("validate runs", unlocks=1),), DecisionAction.CONTINUE, "cur", active=running()
    ),
    "switch: two more deliverables": Row(
        (p("validate runs", unlocks=2),), DecisionAction.DISPATCH, "validate runs", active=running()
    ),
    "switch: higher priority": Row(
        (p("fix outage", priority_obj=True),),
        DecisionAction.DISPATCH,
        "fix outage",
        active=running(),
    ),
    "switch: deadline threat": Row(
        (p("validate runs", minutes=45),),
        DecisionAction.DISPATCH,
        "validate runs",
        active=running(),
        deadline_in=60,
    ),
    "keep while jobs run: unlocks": Row(
        (p("validate runs", unlocks=5),), DecisionAction.CONTINUE, "cur", active=running(jobs=True)
    ),
    "switch while jobs run: priority": Row(
        (p("fix outage", priority_obj=True),),
        DecisionAction.DISPATCH,
        "fix outage",
        active=running(jobs=True),
    ),
    # worked example
    "validate while the third run is queued": Row(
        (p("validate finished runs", unlocks=1),),
        DecisionAction.DISPATCH,
        "validate finished runs",
        goals=(
            goal(
                "run_c",
                GoalState.BLOCKED,
                wake_conditions=(WakeOnJob(JobId("cluster-17")),),
                outstanding_jobs=frozenset({JobId("cluster-17")}),
            ),
        ),
    ),
    "a fourth explainer is deferred": Row(
        (
            p("run a fourth explainer", capability="run_explainer", cost=3),
            p("reconcile eval_split across results", unlocks=1),
        ),
        DecisionAction.DISPATCH,
        "reconcile eval_split across results",
    ),
}


@pytest.mark.parametrize("row", ROWS.values(), ids=ROWS.keys())
def test_decision(row: Row) -> None:
    goals = (*row.goals, *((row.active,) if row.active else ()))
    snap = Snapshot(taken_at=NOW, objectives=objectives(row.deadline_in), goals=goals)
    arbiter = RuleArbiter(
        new_decision_id=lambda: DecisionId("d"), new_goal_id=lambda: GoalId("new")
    )
    decision = arbiter.decide(TRIGGER, snap, row.proposals, SKILLS)

    assert decision.action is row.action, decision.rationale
    [selected] = [a for a in decision.alternatives if a.selected]
    if row.chosen == "cur":
        assert selected.subject == GoalId("cur")
        assert decision.goal_id == GoalId("cur")
    else:
        [match] = [x for x in row.proposals if x.target_outcome == row.chosen]
        assert selected.subject == match.dedup_key
        assert decision.goal_id == GoalId("new")
    assert all(a.reason for a in decision.alternatives)
