"""Builders for research-pack tests."""

from datetime import timedelta
from typing import Any

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import AttemptId, EventId, GoalId, JobId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot
from impetus.domains.research.settings import COMPARISON, Settings
from tests.factories import NOW, OBJ, goal, objective

SETTINGS = Settings()


def result(name: str, split: str, minutes: int = 0, **data: Any) -> Evidence:
    return Evidence(
        source="executor",
        claim=f"explainer {name} finished",
        observed_at=NOW + timedelta(minutes=minutes),
        refs=(f"runs/{name}.json",),
        data={"eval_split": split, **data},
    )


def run(name: str, state: GoalState = GoalState.SATISFIED, *found: Evidence, **fields: Any) -> Goal:
    if state is GoalState.BLOCKED:
        job = JobId(f"job-{name}")
        fields = {
            "allowance": Allowance(goal_id=GoalId(f"run_{name}"), amount=Usage(gpu_hours=3)),
            "wake_conditions": (WakeOnJob(job),),
            "outstanding_jobs": frozenset({job}),
        } | fields
    return goal(
        f"run_{name}",
        state,
        target_outcome=f"run explainer {name}",
        required_capability="run_explainer",
        unlocks=frozenset({COMPARISON}),
        evidence=found,
        **fields,
    )


def state(*goals: Goal, **objective_fields: Any) -> Snapshot:
    budget = Budget(limit=Usage(gpu_hours=10))
    return Snapshot(
        taken_at=NOW, objectives=[objective(**({"budget": budget} | objective_fields))], goals=goals
    )


def finished(
    goal_id: str, *found: Evidence, status: OutcomeStatus = OutcomeStatus.SUCCEEDED
) -> Event:
    return Event(
        id=EventId(f"evt_{goal_id}"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(
            goal_id=GoalId(goal_id),
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=status,
            evidence=found,
        ),
    )


def observed(claim: str, **data: Any) -> Event:
    return Event(
        id=EventId("evt_obs"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="paper_search", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": claim, "refs": [], "data": data},
    )


def requested(text: str = "compare explainers A, B and C") -> Event:
    return Event(
        id=EventId("evt_req"),
        kind=EventKind.USER_REQUEST,
        occurred_at=NOW,
        provenance=Provenance(source="user", received_at=NOW),
        objective_id=OBJ,
        payload={"principal": "alice", "text": text},
    )
