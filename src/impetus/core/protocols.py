"""Interfaces between modules.

Each module implements one of these protocols and depends only on ``core``;
``runtime`` wires concrete implementations together. Protocols are
runtime-checkable so plugin registration can reject objects that are missing
methods, but that check covers names only, not signatures; mypy checks the rest.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from impetus.core.budget import Allowance
from impetus.core.ids import AttemptId, EventId
from impetus.core.records import (
    Capability,
    Decision,
    Event,
    EventKind,
    Goal,
    Objective,
    Proposal,
)
from impetus.core.snapshot import Snapshot


@runtime_checkable
class Clock(Protocol):
    """Source of timezone-aware time, injectable for deterministic tests."""

    def now(self) -> datetime: ...


@runtime_checkable
class Motive(Protocol):
    """A reason to act: turns events into candidate goals.

    Motives receive a read-only snapshot and must not have side effects; the core
    owns adoption, deduplication, and budget allocation.
    """

    @property
    def name(self) -> str: ...

    @property
    def subscriptions(self) -> frozenset[EventKind]:
        """Event kinds this motive wants to see."""
        ...

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]: ...


@runtime_checkable
class CapabilityRegistry(Protocol):
    """Read access to the ways the agent can act."""

    def get(self, name: str) -> Capability | None: ...

    def available(self) -> Sequence[Capability]: ...


@runtime_checkable
class Arbiter(Protocol):
    """Chooses between starting, continuing, waiting, and delivering."""

    def decide(
        self,
        trigger: Event,
        snapshot: Snapshot,
        proposals: Sequence[Proposal],
        capabilities: CapabilityRegistry,
    ) -> Decision: ...


@runtime_checkable
class PlannerAdapter(Protocol):
    """Hands a selected goal to the host planner or tool runtime.

    ``dispatch`` must return promptly; progress and results come back later as
    ``OUTCOME`` events carrying the same ``attempt_id``. Implementations must
    treat a repeated ``attempt_id`` as the same attempt, not a new one.
    """

    def dispatch(self, goal: Goal, allowance: Allowance, attempt_id: AttemptId) -> None: ...


@runtime_checkable
class GoalStore(Protocol):
    """Durable home of objectives, goals, decisions, and processed events."""

    def snapshot(self) -> Snapshot: ...

    def save_objective(self, objective: Objective) -> None: ...

    def save_goal(self, goal: Goal) -> None: ...

    def record_decision(self, decision: Decision) -> None: ...

    def mark_processed(self, event_id: EventId) -> bool:
        """Record that an event was applied. Returns False if it already was."""
        ...
