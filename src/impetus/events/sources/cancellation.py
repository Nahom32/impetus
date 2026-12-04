"""Requests to stop pursuing an objective or goal."""

from dataclasses import dataclass
from datetime import datetime

from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.records import Event, EventKind
from impetus.events.identity import event_id_for, provenance


@dataclass(frozen=True, slots=True, kw_only=True)
class Cancellation:
    principal: str
    reason: str
    objective_id: ObjectiveId | None = None
    goal_id: GoalId | None = None
    request_id: str | None = None
    channel: str = "user"

    def __post_init__(self) -> None:
        if self.objective_id is None and self.goal_id is None:
            raise ValueError("a cancellation must name an objective or a goal")


def normalize(raw: Cancellation, *, received_at: datetime) -> Event:
    # Cancelling the same thing twice is one cancellation.
    return Event(
        id=event_id_for(raw.channel, raw.request_id, "cancel", raw.objective_id, raw.goal_id),
        kind=EventKind.CANCELLATION,
        occurred_at=received_at,
        provenance=provenance(raw.channel, received_at, raw.request_id),
        objective_id=raw.objective_id,
        goal_id=raw.goal_id,
        payload={"principal": raw.principal, "reason": raw.reason},
    )
