from collections.abc import Sequence
from importlib.metadata import EntryPoint
from typing import Any

import pytest

from impetus.core.records import Event, EventKind, Proposal
from impetus.core.snapshot import Snapshot
from impetus.motives import registry as registry_module
from impetus.motives.registry import (
    DuplicateMotiveError,
    MotiveRegistry,
    UnknownMotiveError,
)


class StubMotive:
    def __init__(self, name: str, *kinds: EventKind) -> None:
        self.name = name
        self.subscriptions = frozenset(kinds)

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        return []


OUTCOMES = StubMotive("blocker", EventKind.OUTCOME, EventKind.OBSERVATION)
OBSERVATIONS = StubMotive("evidence", EventKind.OBSERVATION)


def test_register_and_route_by_event_kind() -> None:
    registry = MotiveRegistry([OUTCOMES, OBSERVATIONS])
    assert [m.name for m in registry.motives_for(EventKind.OBSERVATION)] == [
        "blocker",
        "evidence",
    ]
    assert [m.name for m in registry.motives_for(EventKind.OUTCOME)] == ["blocker"]
    assert registry.motives_for(EventKind.TIMER) == []
    assert "blocker" in registry
    assert len(registry) == 2


def test_duplicate_name_refused() -> None:
    registry = MotiveRegistry([OUTCOMES])
    with pytest.raises(DuplicateMotiveError):
        registry.register(StubMotive("blocker", EventKind.TIMER))


def test_non_motive_refused() -> None:
    with pytest.raises(TypeError, match="Motive protocol"):
        MotiveRegistry().register(object())  # type: ignore[arg-type]


def test_motive_must_subscribe_to_something() -> None:
    with pytest.raises(ValueError, match="subscribes to no"):
        MotiveRegistry().register(StubMotive("idle"))


def test_motive_needs_a_name() -> None:
    with pytest.raises(ValueError, match="needs a name"):
        MotiveRegistry().register(StubMotive(" ", EventKind.TIMER))


def test_unregister() -> None:
    registry = MotiveRegistry([OUTCOMES])
    assert registry.unregister("blocker") is OUTCOMES
    with pytest.raises(UnknownMotiveError):
        registry.unregister("blocker")


def fake_entry_points(monkeypatch: pytest.MonkeyPatch, targets: dict[str, Any]) -> None:
    def load(self: EntryPoint) -> Any:
        return targets[self.name]

    eps = [EntryPoint(name, f"pkg:{name}", "impetus.motives") for name in targets]
    monkeypatch.setattr(EntryPoint, "load", load)
    monkeypatch.setattr(registry_module, "entry_points", lambda group: eps)


def test_discover_instances_and_factories(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_entry_points(
        monkeypatch,
        {"blocker": OUTCOMES, "evidence": lambda: StubMotive("evidence", EventKind.OBSERVATION)},
    )
    registry = MotiveRegistry()
    assert registry.discover() == ["blocker", "evidence"]
    assert len(registry) == 2


def test_discover_rejects_non_motives(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_entry_points(monkeypatch, {"bad": lambda: "not a motive"})
    with pytest.raises(TypeError, match="does not provide a Motive"):
        MotiveRegistry().discover()
