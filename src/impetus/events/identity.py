"""Stable event IDs and provenance.

An event's ID is derived from where it came from and what identifies it there,
so a message delivered twice normalizes to the same ID and the apply-once guard
can recognise the repeat. Only inputs with nothing to key on get a random ID.
"""

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime

from impetus.core.ids import EventId, new_event_id
from impetus.core.records import Provenance

_PREFIX = "evt_"
_DIGEST_CHARS = 32


def canonical(value: object) -> str:
    """Deterministic JSON text for hashing: sorted keys, no whitespace."""
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=_fallback
        )
    except ValueError as exc:
        raise ValueError(f"cannot derive a stable key: {exc}") from exc


def _fallback(value: object) -> object:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, frozenset | set):
        return sorted(value, key=canonical)
    raise TypeError(f"{type(value).__name__} is not JSON-serializable")


def stable_event_id(source: str, *key: object) -> EventId:
    """An ID that is the same whenever ``source`` delivers the same ``key``."""
    if not source.strip():
        raise ValueError("source must not be empty")
    if not key:
        raise ValueError("a stable event ID needs at least one key part")
    digest = hashlib.sha256(canonical([source, *key]).encode()).hexdigest()
    return EventId(_PREFIX + digest[:_DIGEST_CHARS])


def event_id_for(source: str, external_ref: str | None, *fallback_key: object) -> EventId:
    """Key on ``external_ref`` if the source has one, else on ``fallback_key``.

    With neither, the input has no identity to deduplicate on and gets a fresh
    random ID.
    """
    if external_ref is not None:
        return stable_event_id(source, "ref", external_ref)
    if fallback_key:
        return stable_event_id(source, "content", *fallback_key)
    return new_event_id()


def provenance(source: str, received_at: datetime, external_ref: str | None = None) -> Provenance:
    return Provenance(source=source, received_at=received_at, external_ref=external_ref)
