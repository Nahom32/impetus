"""Helpers shared by interpreters."""

import math
from collections.abc import Sequence

from impetus.core.records import Event, EventKind, observed_evidence


def event_text(event: Event) -> str:
    """The free text an event carries, or "" if it has none."""
    match event.kind:
        case EventKind.USER_REQUEST:
            return str(event.payload.get("text", ""))
        case EventKind.OBSERVATION:
            return observed_evidence(event).claim
        case EventKind.OUTCOME:
            assert event.outcome is not None
            return "\n".join(e.claim for e in event.outcome.evidence)
        case EventKind.CANCELLATION:
            return str(event.payload.get("reason", ""))
        case EventKind.TIMER:
            return str(event.payload.get("name", ""))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity; vectors of different lengths are padded with zeros."""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return 0.0 if norm == 0 else dot / norm
