"""Snapshots and events from the design doc's worked example.

The objective: compare three temporal graph explainers (A, B, C) under a fixed
compute budget. Runs A and B have finished; run C is queued.
"""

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
from tests.factories import NOW, OBJ, goal, objective

COMPARISON = "comparison table"
JOB_C = JobId("cluster-17")


def result(run: str, split: str) -> Evidence:
    return Evidence(
        source="executor",
        claim=f"explainer {run} finished",
        observed_at=NOW,
        refs=(f"run-{run}",),
        data={"eval_split": split, "fidelity": 0.8},
    )


def run(name: str, state: GoalState, *found: Evidence, **overrides: Any) -> Goal:
    return goal(
        f"run_{name}",
        state,
        target_outcome=f"run explainer {name}",
        unlocks=frozenset({COMPARISON}),
        evidence=found,
        **overrides,
    )


RUN_A = run("a", GoalState.SATISFIED, result("A", "split-1"))
RUN_C_QUEUED = run(
    "c",
    GoalState.BLOCKED,
    allowance=Allowance(goal_id=GoalId("run_c"), amount=Usage(gpu_hours=3)),
    wake_conditions=(WakeOnJob(JOB_C),),
    outstanding_jobs=frozenset({JOB_C}),
)


def two_runs_finished(split_b: str) -> Snapshot:
    """Runs A and B are done; C waits on its cluster job."""
    return Snapshot(
        taken_at=NOW,
        objectives=[objective(budget=Budget(limit=Usage(gpu_hours=10), spent=Usage(gpu_hours=6)))],
        goals=[RUN_A, run("b", GoalState.SATISFIED, result("B", split_b)), RUN_C_QUEUED],
    )


def outcome(goal_id: str, status: OutcomeStatus, *found: Evidence) -> Event:
    return Event(
        id=EventId(f"evt_{goal_id}_{status}"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(
            goal_id=GoalId(goal_id),
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=status,
            job_id=JOB_C if goal_id == "run_c" else None,
            evidence=found,
        ),
    )


def observation(claim: str, **data: object) -> Event:
    return Event(
        id=EventId("evt_obs"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="monitor", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": claim, "refs": [], "data": data},
    )
