"""An interpreter's reading of an earlier event, recorded as an observation.

The event ID depends only on the interpreter, its version, and the source
event, so a replay recognises the interpretation as already recorded and need
not consult the interpreter (or its model) again.
"""

from dataclasses import dataclass
from datetime import datetime

from impetus.core.ids import EventId
from impetus.core.records import Event, EventKind, Interpretation
from impetus.events.identity import provenance, stable_event_id

SOURCE_PREFIX = "interpreter:"


@dataclass(frozen=True, slots=True, kw_only=True)
class Interpreted:
    source: Event
    """The event that was interpreted."""
    interpretation: Interpretation


def interpretation_event_id(interpreter: str, version: str, source: EventId) -> EventId:
    return stable_event_id(SOURCE_PREFIX + interpreter, version, source)


def is_interpretation(event: Event) -> bool:
    return event.provenance.source.startswith(SOURCE_PREFIX)


def normalize(raw: Interpreted, *, received_at: datetime) -> Event:
    """An ``OBSERVATION`` whose evidence summarises the findings.

    ``data`` carries the findings themselves, the interpreter, version, and
    model, and the ``usage`` the interpretation cost. ``refs`` start with the
    source event's ID. The observation concerns the same objective as the
    source event, and the same goal unless there were no findings to attach.
    """
    source, result = raw.source, raw.interpretation
    findings = [
        {
            "claim": f.claim,
            "refs": list(f.refs),
            "data": f.data,
            "confidence": f.confidence,
        }
        for f in result.findings
    ]
    claim = "; ".join(f.claim for f in result.findings) or f"nothing found in {source.id}"
    refs = [source.id, *dict.fromkeys(r for f in result.findings for r in f.refs)]
    return Event(
        id=interpretation_event_id(result.interpreter, result.version, source.id),
        kind=EventKind.OBSERVATION,
        occurred_at=received_at,
        provenance=provenance(SOURCE_PREFIX + result.interpreter, received_at, source.id),
        objective_id=source.objective_id,
        goal_id=source.goal_id if result.findings else None,
        payload={
            "claim": claim,
            "refs": refs,
            "data": {
                "interpreter": result.interpreter,
                "version": result.version,
                "model": result.model,
                "usage": result.usage.as_dict(),
                "findings": findings,
                "notes": list(result.notes),
            },
        },
    )
