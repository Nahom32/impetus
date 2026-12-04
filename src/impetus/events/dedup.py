"""Apply-once guard.

An event is recorded in the same transaction as the changes it causes. If the
event ID is already recorded the handler is skipped; if the handler fails, the
transaction rolls back and the event stays unrecorded, so a redelivery applies
it in full. Either way each event takes effect exactly once.
"""

from collections.abc import Callable
from dataclasses import dataclass

from impetus.core.protocols import GoalStore, UnitOfWork
from impetus.core.records import Event


@dataclass(frozen=True, slots=True)
class Applied[T]:
    event: Event
    duplicate: bool
    """True if the event had already been applied and nothing was done."""
    result: T | None = None


def apply_once[T](
    store: GoalStore, event: Event, handler: Callable[[UnitOfWork, Event], T]
) -> Applied[T]:
    """Run ``handler`` for ``event`` unless the event was already applied."""
    with store.transaction() as uow:
        if not uow.record_event(event):
            return Applied(event, duplicate=True)
        return Applied(event, duplicate=False, result=handler(uow, event))
