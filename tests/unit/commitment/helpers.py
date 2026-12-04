"""Builders for commitment tests."""

from typing import Any

from impetus.core.ids import DecisionId, DedupKey, EventId, GoalId
from impetus.core.records import Alternative, Decision, DecisionAction
from tests.factories import NOW, OBJ

NEW = GoalId("goal_new")


def decision(
    action: DecisionAction = DecisionAction.DISPATCH,
    goal_id: GoalId | None = NEW,
    *alternatives: Alternative,
    decision_id: str = "dec_1",
    **overrides: Any,
) -> Decision:
    fields: dict[str, Any] = {
        "id": DecisionId(decision_id),
        "trigger": EventId("evt_1"),
        "action": action,
        "rationale": "the highest-ranked admitted work",
        "decided_at": NOW,
        "budgets": {},
        "goal_id": goal_id,
        "objective_id": OBJ,
        "alternatives": alternatives,
    }
    return Decision(**(fields | overrides))


def chose(subject: GoalId | DedupKey) -> Alternative:
    return Alternative(subject=subject, selected=True, reason="best")


def ranked_lower(subject: GoalId | DedupKey) -> Alternative:
    return Alternative(subject=subject, selected=False, reason="ranked lower")


def excluded(subject: GoalId | DedupKey) -> Alternative:
    return Alternative(subject=subject, selected=False, reason="over budget", eligible=False)
