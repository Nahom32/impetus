"""Progress and results reported by the executor for a dispatched attempt."""

from dataclasses import dataclass, field
from datetime import datetime

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.records import Event, EventKind, Evidence, Outcome, OutcomeStatus
from impetus.events.identity import event_id_for, provenance


@dataclass(frozen=True, slots=True, kw_only=True)
class Callback:
    goal_id: GoalId
    attempt_id: AttemptId
    status: OutcomeStatus
    reported_at: datetime
    job_id: JobId | None = None
    evidence: tuple[Evidence, ...] = ()
    artifacts: tuple[str, ...] = ()
    usage: Usage = field(default_factory=Usage)
    """Cumulative usage of the attempt so far."""
    sequence: int | None = None
    """The executor's ordinal for this report, if it numbers them."""
    external_ref: str | None = None
    """The executor's ID for this report, if it has one."""
    channel: str = "executor"


def _content_key(raw: Callback) -> tuple[object, ...]:
    evidence = [
        {
            "source": e.source,
            "claim": e.claim,
            "observed_at": e.observed_at,
            "refs": e.refs,
            "data": e.data,
        }
        for e in raw.evidence
    ]
    return (
        raw.attempt_id,
        raw.job_id,
        raw.status.value,
        raw.sequence,
        raw.usage.as_dict(),
        raw.artifacts,
        evidence,
    )


def normalize(raw: Callback, *, received_at: datetime) -> Event:
    # A redelivered report has identical content, so the content key catches
    # it even when the executor provides no report ID.
    return Event(
        id=event_id_for(raw.channel, raw.external_ref, *_content_key(raw)),
        kind=EventKind.OUTCOME,
        occurred_at=raw.reported_at,
        provenance=provenance(raw.channel, received_at, raw.external_ref),
        outcome=Outcome(
            goal_id=raw.goal_id,
            attempt_id=raw.attempt_id,
            status=raw.status,
            job_id=raw.job_id,
            evidence=raw.evidence,
            artifacts=raw.artifacts,
            usage=raw.usage,
        ),
        payload={} if raw.sequence is None else {"sequence": raw.sequence},
    )
