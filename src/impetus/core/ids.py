"""Identifier types and helpers.

IDs are opaque strings with a short prefix naming the record kind, so a stray ID
in a log or decision trace is self-describing. Random IDs use UUID4; attempt IDs
and deduplication keys are deterministic so they survive restarts.
"""

import hashlib
import re
import uuid
from typing import NewType

EventId = NewType("EventId", str)
ObjectiveId = NewType("ObjectiveId", str)
GoalId = NewType("GoalId", str)
AttemptId = NewType("AttemptId", str)
DecisionId = NewType("DecisionId", str)
JobId = NewType("JobId", str)
"""An identifier assigned by an external executor; never generated here."""
DedupKey = NewType("DedupKey", str)
SnapshotId = NewType("SnapshotId", str)
"""Names a recorded snapshot by its content, so the same state always has the same ID."""

_WHITESPACE = re.compile(r"\s+")


def _random(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def new_event_id() -> EventId:
    return EventId(_random("evt"))


def new_objective_id() -> ObjectiveId:
    return ObjectiveId(_random("obj"))


def new_goal_id() -> GoalId:
    return GoalId(_random("goal"))


def new_decision_id() -> DecisionId:
    return DecisionId(_random("dec"))


def attempt_id(goal_id: GoalId, attempt: int) -> AttemptId:
    """Return the ID of a goal's ``attempt``-th dispatch (1-based).

    Deterministic, so a dispatch that was committed before a crash can be matched
    against executor job records instead of being retried blindly.
    """
    if attempt < 1:
        raise ValueError(f"attempt numbers start at 1, got {attempt}")
    return AttemptId(f"{goal_id}/attempt-{attempt}")


def normalize_outcome(outcome: str) -> str:
    """Collapse whitespace and case so trivially different phrasings match."""
    return _WHITESPACE.sub(" ", outcome).strip().casefold()


def dedup_key(objective_id: ObjectiveId, outcome: str) -> DedupKey:
    """Return the stable key under which proposals for the same outcome merge."""
    normalized = normalize_outcome(outcome)
    if not normalized:
        raise ValueError("outcome must not be empty")
    digest = hashlib.sha256(f"{objective_id}\x00{normalized}".encode()).hexdigest()
    return DedupKey(f"dk_{digest[:32]}")
