import pytest

from impetus.core.ids import EventId
from impetus.core.protocols import GoalStore, UnitOfWork
from impetus.core.records import Event, EventKind
from impetus.events.dedup import apply_once
from impetus.events.identity import provenance
from tests.factories import NOW, OBJ, objective


def event(event_id: str = "evt_1") -> Event:
    return Event(
        id=EventId(event_id),
        kind=EventKind.USER_REQUEST,
        occurred_at=NOW,
        provenance=provenance("user", NOW),
    )


class Recorder:
    def __init__(self) -> None:
        self.calls: list[EventId] = []

    def __call__(self, uow: UnitOfWork, event: Event) -> int:
        self.calls.append(event.id)
        uow.save_objective(objective())
        return len(self.calls)


def test_first_delivery_runs_the_handler(store: GoalStore) -> None:
    handler = Recorder()
    applied = apply_once(store, event(), handler)
    assert not applied.duplicate
    assert applied.result == 1
    assert applied.event == event()
    assert OBJ in store.snapshot().objectives


def test_redelivery_is_skipped(store: GoalStore) -> None:
    handler = Recorder()
    apply_once(store, event(), handler)
    again = apply_once(store, event(), handler)
    assert again.duplicate
    assert again.result is None
    assert handler.calls == [EventId("evt_1")]


def test_distinct_events_each_apply(store: GoalStore) -> None:
    handler = Recorder()
    apply_once(store, event("evt_1"), handler)
    apply_once(store, event("evt_2"), handler)
    assert handler.calls == [EventId("evt_1"), EventId("evt_2")]


def test_failed_handler_leaves_the_event_unapplied(store: GoalStore) -> None:
    def failing(uow: UnitOfWork, event: Event) -> None:
        uow.save_objective(objective())
        raise RuntimeError("crashed mid-apply")

    with pytest.raises(RuntimeError):
        apply_once(store, event(), failing)
    assert OBJ not in store.snapshot().objectives

    handler = Recorder()
    applied = apply_once(store, event(), handler)
    assert not applied.duplicate
    assert handler.calls == [EventId("evt_1")]
