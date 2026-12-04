"""Motive plugins by name, which event kinds each one wants to see, and the
proposal round that asks them for proposals.

Motives get the event and an immutable ``Snapshot`` and nothing else: no store,
no unit of work. Every record reachable from a snapshot is frozen, including the
contents of free-form ``data`` and ``payload`` mappings, so a motive cannot
change state; it can only propose.
"""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points

from impetus.core.protocols import Motive
from impetus.core.records import Event, EventKind, Proposal
from impetus.core.snapshot import Snapshot
from impetus.motives.matching import OutcomeMatcher
from impetus.motives.merge import merge

ENTRY_POINT_GROUP = "impetus.motives"
"""Packages publish motives under this entry-point group. Each entry point
names a ``Motive`` instance, or a zero-argument callable that returns one."""


class DuplicateMotiveError(ValueError):
    """A motive with this name is already registered."""


class UnknownMotiveError(LookupError):
    """No motive with this name is registered."""


@dataclass(frozen=True, slots=True)
class MotiveFailure:
    """A motive that raised, or a proposal it made that was rejected."""

    motive: str
    reason: str


@dataclass(frozen=True, slots=True)
class ProposalRound:
    proposals: tuple[Proposal, ...]
    """Merged: one per objective and outcome."""
    failures: tuple[MotiveFailure, ...] = ()


class MotiveRegistry:
    """Registered motives and how a round of proposals is collected.

    With a ``matcher``, proposals worded differently but meaning the same are
    aligned before merging (see ``matching.py``); without one, only proposals
    whose outcomes normalize to the same text merge.
    """

    def __init__(
        self, motives: Iterable[Motive] = (), *, matcher: OutcomeMatcher | None = None
    ) -> None:
        self._motives: dict[str, Motive] = {}
        self._matcher = matcher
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

    def propose(self, event: Event, snapshot: Snapshot) -> ProposalRound:
        """Ask every subscribed motive for proposals and merge them.

        A motive that raises is skipped, and a proposal that names another
        motive as its author or an objective missing from the snapshot is
        rejected; both are reported as failures so one faulty plugin cannot
        stop the others.
        """
        proposals: list[Proposal] = []
        failures: list[MotiveFailure] = []
        for motive in self.motives_for(event.kind):
            try:
                made = list(motive.propose(event, snapshot))
            except Exception as exc:
                failures.append(MotiveFailure(motive.name, f"{type(exc).__name__}: {exc}"))
                continue
            for proposal in made:
                if (problem := _problem(motive, proposal, snapshot)) is not None:
                    failures.append(MotiveFailure(motive.name, problem))
                else:
                    proposals.append(proposal)
        if self._matcher is not None:
            try:
                proposals = self._matcher.align(proposals, snapshot)
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}; merged exact matches only"
                failures.append(MotiveFailure(self._matcher.name, reason))
        return ProposalRound(tuple(merge(proposals)), tuple(failures))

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


def _problem(motive: Motive, proposal: object, snapshot: Snapshot) -> str | None:
    if not isinstance(proposal, Proposal):
        return f"returned {type(proposal).__name__}, not a Proposal"
    if proposal.proposed_by != motive.name:
        return f"proposal for {proposal.target_outcome!r} claims to be by {proposal.proposed_by}"
    if proposal.objective_id not in snapshot.objectives:
        return f"proposal for {proposal.target_outcome!r} names unknown {proposal.objective_id}"
    return None
