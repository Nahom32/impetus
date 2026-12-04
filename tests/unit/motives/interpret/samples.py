from typing import Any

from impetus.core.ids import AttemptId, EventId, GoalId
from impetus.core.records import Event, EventKind, Outcome, OutcomeStatus, Provenance
from tests.factories import NOW, OBJ, evidence


def event(kind: EventKind = EventKind.USER_REQUEST, **payload: Any) -> Event:
    outcome = None
    if kind is EventKind.OUTCOME:
        outcome = Outcome(
            goal_id=GoalId("g"),
            attempt_id=AttemptId("g/attempt-1"),
            status=OutcomeStatus.FAILED,
            evidence=(evidence("CUDA out of memory"), evidence("job 17 killed")),
        )
    return Event(
        id=EventId("evt_1"),
        kind=kind,
        occurred_at=NOW,
        provenance=Provenance(source="test", received_at=NOW),
        objective_id=OBJ,
        outcome=outcome,
        payload=payload,
    )


def request(text: str) -> Event:
    return event(EventKind.USER_REQUEST, principal="ana", text=text)
