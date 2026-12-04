"""Builders for support-pack tests."""

from datetime import timedelta
from typing import Any

from impetus.core.budget import Budget, Usage
from impetus.core.ids import AttemptId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
)
from impetus.core.snapshot import Snapshot
from impetus.domains.support.settings import Settings
from tests.factories import NOW, OBJ, goal, objective

SETTINGS = Settings()


def found(claim: str, minutes: int = 0, **data: Any) -> Evidence:
    return Evidence(
        source="executor", claim=claim, observed_at=NOW + timedelta(minutes=minutes), data=data
    )


def work(
    name: str, outcome: str, state: GoalState = GoalState.SATISFIED, *evidence: Evidence
) -> Goal:
    return goal(name, state, target_outcome=outcome, evidence=evidence)


def state(*goals: Goal) -> Snapshot:
    return Snapshot(
        taken_at=NOW,
        objectives=[objective(budget=Budget(limit=Usage(credits=20)))],
        goals=goals,
    )


def finished(
    goal_id: str, *evidence: Evidence, status: OutcomeStatus = OutcomeStatus.SUCCEEDED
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
            evidence=evidence,
        ),
    )


def ticket(text: str = "uploads crash on version 2.3") -> Event:
    return Event(
        id=EventId("evt_ticket"),
        kind=EventKind.USER_REQUEST,
        occurred_at=NOW,
        provenance=Provenance(source="helpdesk", received_at=NOW),
        objective_id=OBJ,
        payload={"principal": "customer", "text": text},
    )


def observed(claim: str, **data: Any) -> Event:
    return Event(
        id=EventId("evt_obs"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW,
        provenance=Provenance(source="helpdesk", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": claim, "refs": [], "data": data},
    )
