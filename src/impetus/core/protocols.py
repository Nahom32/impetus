"""Interfaces between modules.

Each module implements one of these protocols and depends only on ``core``;
``runtime`` wires concrete implementations together. Protocols are
runtime-checkable so plugin registration can reject objects that are missing
methods, but that check covers names only, not signatures; mypy checks the rest.
"""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Protocol, runtime_checkable

from impetus.core.budget import Allowance, Usage
from impetus.core.ids import AttemptId, EventId, GoalId, SnapshotId
from impetus.core.records import (
    CancelRequest,
    Capability,
    Decision,
    DispatchRequest,
    Event,
    EventKind,
    Feasibility,
    Goal,
    Interpretation,
    ModelReply,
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
class Interpreter(Protocol):
    """Adds meaning to an event, e.g. by classifying free text.

    Interpretations are recorded as events of their own, keyed by the
    interpreter's name and version and the source event, so each event is
    interpreted once per interpreter version, however often it is replayed.
    Like motives, interpreters get a read-only snapshot and must not have side
    effects other than calling models.
    """

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str:
        """Change this when the interpreter's behaviour changes, to reinterpret events."""
        ...

    @property
    def subscriptions(self) -> frozenset[EventKind]: ...

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        """Return ``None`` if the event is not something this interpreter reads."""
        ...


@runtime_checkable
class CapabilityRegistry(Protocol):
    """Read access to the ways the agent can act."""

    def get(self, name: str) -> Capability | None: ...

    def available(self) -> Sequence[Capability]: ...

    def assess(self, candidate: Proposal | Goal, snapshot: Snapshot) -> Feasibility:
        """Can ``candidate`` use its required capability now, and at what cost?

        Checks the objective's permitted capabilities, the agent's permissions,
        and the capability's preconditions against ``snapshot``.
        """
        ...


@runtime_checkable
class DeliveryCheck(Protocol):
    """Whether an objective's own checks pass, so it can be delivered now.

    Goal-level completion says when one piece of work is done; this says when
    the objective as a whole is. Work the objective no longer needs (an extra
    the user did not ask for, say) does not hold delivery back.
    """

    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        """Why the objective can be delivered, or ``None`` if it cannot yet."""
        ...


@runtime_checkable
class RemainingWork(Protocol):
    """How much work an objective has left, so urgency can look beyond the next step.

    A domain pack knows the steps an objective goes through, including those
    not yet proposed; the core sees only the goals proposed so far.
    """

    def minutes(self, objective: Objective, snapshot: Snapshot) -> float | None:
        """Minutes of work the objective has left, or ``None`` if unknown."""
        ...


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
class ModelClient(Protocol):
    """A language model behind a provider's API.

    ``usage`` on each reply is charged to the objective the call served, in the
    same resource units as the rest of the budget (e.g. ``model_tokens``).
    """

    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    def complete(self, prompt: str, *, system: str = "") -> ModelReply: ...

    def estimate(self, prompt: str, *, system: str = "") -> Usage:
        """The expected cost of ``complete`` with these arguments."""
        ...


@runtime_checkable
class Embedder(Protocol):
    """Maps texts to vectors whose cosine similarity reflects meaning."""

    @property
    def model(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class StoreError(Exception):
    """A store operation was refused; the transaction should be rolled back."""


class ConflictError(StoreError):
    """A record with the same identity already exists."""


@runtime_checkable
class UnitOfWork(Protocol):
    """Reads and writes inside one store transaction.

    Everything written through a unit of work commits together or not at all,
    so a goal transition, the decision behind it, and the dispatch request it
    produces are never persisted separately. ``snapshot`` reflects the writes
    made so far in this transaction and nothing committed by anyone else since
    it began.
    """

    def snapshot(self) -> Snapshot: ...

    def record_event(self, event: Event) -> bool:
        """Persist an event. Returns False, writing nothing, if it was already recorded."""
        ...

    def outcomes_for(self, attempt_id: AttemptId) -> Sequence[Event]:
        """``OUTCOME`` events recorded for an attempt, in the order they were recorded.

        Includes events recorded earlier in this transaction.
        """
        ...

    def save_objective(self, objective: Objective) -> None: ...

    def save_goal(self, goal: Goal) -> None:
        """Insert or update a goal.

        New goals must be Candidates, and an update must be a legal lifecycle move
        from the stored state. Raises ``StoreError`` or ``LifecycleError`` otherwise.
        """
        ...

    def record_snapshot(self, snapshot: Snapshot) -> SnapshotId:
        """Persist the objectives and goals in ``snapshot``; returns its content ID.

        Recording the same state again stores nothing new and returns the same ID.
        """
        ...

    def record_decision(self, decision: Decision) -> None:
        """Persist a decision. Its ``snapshot_id``, if any, must already be recorded."""
        ...

    def enqueue_dispatch(self, request: DispatchRequest) -> None: ...

    def mark_dispatched(self, attempt_id: AttemptId) -> DispatchRequest:
        """Record that the executor accepted a request; returns the updated request."""
        ...

    def enqueue_cancel(self, request: CancelRequest) -> bool:
        """Persist a request to stop an attempt. Returns False, writing nothing,
        if the attempt's cancellation was already requested."""
        ...

    def mark_cancel_sent(self, attempt_id: AttemptId) -> CancelRequest:
        """Record that a cancellation was sent; returns the updated request."""
        ...


@runtime_checkable
class GoalStore(Protocol):
    """Durable home of objectives, goals, decisions, events, and dispatch requests.

    Writes that would break a snapshot invariant are refused as they are made, so
    committed state always yields a valid ``Snapshot``. An exception escaping a
    ``transaction`` block rolls back everything written in it. Store-level reads
    are refused while a transaction is open; read through the unit of work.
    """

    def transaction(self) -> AbstractContextManager[UnitOfWork]: ...

    def snapshot(self) -> Snapshot:
        """A consistent read outside any transaction."""
        ...

    def pending_dispatches(self) -> Sequence[DispatchRequest]:
        """Requests not yet accepted by the executor, oldest first."""
        ...

    def dispatch_request(self, attempt_id: AttemptId) -> DispatchRequest | None: ...

    def pending_cancels(self) -> Sequence[CancelRequest]:
        """Cancellations not yet sent to the executor, oldest first."""
        ...

    def cancel_request(self, attempt_id: AttemptId) -> CancelRequest | None: ...

    def has_event(self, event_id: EventId) -> bool:
        """Whether an event with this ID has been recorded (and committed)."""
        ...

    def event(self, event_id: EventId) -> Event | None:
        """The recorded (and committed) event with this ID, e.g. a decision's trigger."""
        ...

    def decisions(self) -> Sequence[Decision]:
        """All recorded decisions, oldest first."""
        ...

    def load_snapshot(self, snapshot_id: SnapshotId) -> Snapshot | None:
        """A recorded snapshot, as of when it was first recorded.

        Snapshots are stored by content, so a state seen again later keeps the
        time it was first recorded. A decision depends on its own time: to see a
        decision's state as it was decided, use ``trace.at_decision_time``.
        """
        ...

    def events_for(self, goal_id: GoalId) -> Sequence[Event]:
        """Events naming the goal, in the order they were recorded."""
        ...
