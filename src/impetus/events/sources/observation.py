"""Observations from tools, monitors, or other agents."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.records import Event, EventKind, Evidence
from impetus.events.identity import event_id_for, provenance


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation:
    source: str
    """What observed it; becomes the evidence source and the event's channel."""
    claim: str
    observed_at: datetime
    refs: tuple[str, ...] = ()
    data: Mapping[str, object] = field(default_factory=dict, hash=False)
    objective_id: ObjectiveId | None = None
    goal_id: GoalId | None = None
    """The goal the observation bears on, if known."""
    external_ref: str | None = None


def normalize(raw: Observation, *, received_at: datetime) -> Event:
    # Validate through Evidence so a malformed observation fails at the edge.
    evidence = Evidence(
        source=raw.source,
        claim=raw.claim,
        observed_at=raw.observed_at,
        refs=raw.refs,
        data=raw.data,
    )
    payload = {"claim": evidence.claim, "refs": list(evidence.refs), "data": dict(evidence.data)}
    return Event(
        id=event_id_for(
            raw.source,
            raw.external_ref,
            payload,
            raw.observed_at,
            raw.objective_id,
            raw.goal_id,
        ),
        kind=EventKind.OBSERVATION,
        occurred_at=raw.observed_at,
        provenance=provenance(raw.source, received_at, raw.external_ref),
        objective_id=raw.objective_id,
        goal_id=raw.goal_id,
        payload=payload,
    )


def evidence_of(event: Event) -> Evidence:
    """The evidence an observation event carries."""
    if event.kind is not EventKind.OBSERVATION:
        raise ValueError(f"{event.id} is a {event.kind} event, not an observation")
    payload = event.payload
    refs = payload.get("refs", ())
    data = payload.get("data", {})
    if not isinstance(refs, list | tuple) or not isinstance(data, Mapping):
        raise ValueError(f"{event.id} has a malformed observation payload")
    return Evidence(
        source=event.provenance.source,
        claim=str(payload["claim"]),
        observed_at=event.occurred_at,
        refs=tuple(str(ref) for ref in refs),
        data=data,
    )
