"""Motive plugins by name, and which event kinds each one wants to see."""

from collections.abc import Callable, Iterable, Iterator
from importlib.metadata import EntryPoint, entry_points

from impetus.core.protocols import Motive
from impetus.core.records import EventKind

ENTRY_POINT_GROUP = "impetus.motives"
"""Packages publish motives under this entry-point group. Each entry point
names a ``Motive`` instance, or a zero-argument callable that returns one."""


class DuplicateMotiveError(ValueError):
    """A motive with this name is already registered."""


class UnknownMotiveError(LookupError):
    """No motive with this name is registered."""


class MotiveRegistry:
    def __init__(self, motives: Iterable[Motive] = ()) -> None:
        self._motives: dict[str, Motive] = {}
        for motive in motives:
            self.register(motive)

    def register(self, motive: Motive) -> None:
        if not isinstance(motive, Motive):
            raise TypeError(f"{motive!r} does not implement the Motive protocol")
        if not motive.name.strip():
            raise ValueError("a motive needs a name")
        if not motive.subscriptions:
            raise ValueError(f"motive {motive.name} subscribes to no event kinds")
        if motive.name in self._motives:
            raise DuplicateMotiveError(f"motive {motive.name} is already registered")
        self._motives[motive.name] = motive

    def unregister(self, name: str) -> Motive:
        try:
            return self._motives.pop(name)
        except KeyError:
            raise UnknownMotiveError(f"no motive named {name}") from None

    def discover(self, group: str = ENTRY_POINT_GROUP) -> list[str]:
        """Register every motive published under ``group``; returns their names."""
        loaded = [_load(ep) for ep in entry_points(group=group)]
        for motive in loaded:
            self.register(motive)
        return [m.name for m in loaded]

    def motives_for(self, kind: EventKind) -> list[Motive]:
        """Motives subscribed to ``kind``, by name."""
        return [m for m in self if kind in m.subscriptions]

    def __contains__(self, name: object) -> bool:
        return name in self._motives

    def __len__(self) -> int:
        return len(self._motives)

    def __iter__(self) -> Iterator[Motive]:
        return iter(sorted(self._motives.values(), key=lambda m: m.name))


def _load(entry_point: EntryPoint) -> Motive:
    target = entry_point.load()
    if isinstance(target, Motive):
        return target
    if callable(target):
        factory: Callable[[], object] = target
        made = factory()
        if isinstance(made, Motive):
            return made
    raise TypeError(f"entry point {entry_point.name} does not provide a Motive")
