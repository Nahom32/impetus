"""Requests and instructions from the user."""

from dataclasses import dataclass
from datetime import datetime

from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.records import Event, EventKind
from impetus.events.identity import event_id_for, provenance


@dataclass(frozen=True, slots=True, kw_only=True)
class UserRequest:
    principal: str
    text: str
    objective_id: ObjectiveId | None = None
    """The objective the request is about, if the channel knows it."""
    goal_id: GoalId | None = None
    message_id: str | None = None
    """The message's ID in its channel; repeats with the same ID are one request."""
    sent_at: datetime | None = None
    channel: str = "user"


def normalize(raw: UserRequest, *, received_at: datetime) -> Event:
    # Without a message ID, the same text from the same person at the same time
    # is a redelivery; without a send time either, it cannot be told apart from
    # a genuine repeat ("yes", "yes"), so it gets a fresh ID.
    key = () if raw.sent_at is None else (raw.principal, raw.text, raw.sent_at)
    return Event(
        id=event_id_for(raw.channel, raw.message_id, *key),
        kind=EventKind.USER_REQUEST,
        occurred_at=raw.sent_at or received_at,
        provenance=provenance(raw.channel, received_at, raw.message_id),
        objective_id=raw.objective_id,
        goal_id=raw.goal_id,
        payload={"principal": raw.principal, "text": raw.text},
    )
