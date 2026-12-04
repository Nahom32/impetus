"""Deadlines and scheduled wake-ups."""

from dataclasses import dataclass
from datetime import datetime

from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.records import Event, EventKind
from impetus.events.identity import provenance, stable_event_id


@dataclass(frozen=True, slots=True, kw_only=True)
class Timer:
    name: str
    """What the timer is for, e.g. "deadline" or "recheck"."""
    fire_at: datetime
    """When it was scheduled to fire; a timer fires once per (name, time)."""
    objective_id: ObjectiveId | None = None
    goal_id: GoalId | None = None
    channel: str = "timer"


def normalize(raw: Timer, *, received_at: datetime) -> Event:
    return Event(
        id=stable_event_id(raw.channel, raw.name, raw.fire_at, raw.objective_id, raw.goal_id),
        kind=EventKind.TIMER,
        occurred_at=raw.fire_at,
        provenance=provenance(raw.channel, received_at),
        objective_id=raw.objective_id,
        goal_id=raw.goal_id,
        payload={"name": raw.name},
    )
