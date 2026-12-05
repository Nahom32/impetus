"""Goal lifecycle: states and the legal transitions between them.

    Candidate -> Ready -> Active -> Satisfied
                   ^        |
                   |        +-> Suspended -+
                   |        +-> Blocked ---+--> Ready
    any open state -> Closed

Satisfied and Closed are terminal. Closing a goal requires a ``ClosureReason``.
"""

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Final


class GoalState(StrEnum):
    CANDIDATE = "candidate"
    """Proposed, not yet admitted."""
    READY = "ready"
    """Admitted and runnable; waiting to be selected."""
    ACTIVE = "active"
    """Selected, with an allowance reserved. At most one goal is active."""
    SUSPENDED = "suspended"
    """Interrupted for more valuable work; has a checkpoint and resumption condition."""
    BLOCKED = "blocked"
    """Waiting on an external event such as a job or dependency."""
    SATISFIED = "satisfied"
    """Observable evidence passed the completion check."""
    CLOSED = "closed"
    """Ended without satisfaction; see the closure reason."""


class ClosureReason(StrEnum):
    CANCELLED = "cancelled"
    """A user or policy withdrew the goal or its objective."""
    EXPIRED = "expired"
    """A deadline passed before the goal could be satisfied."""
    FAILED = "failed"
    """An unrecoverable failure; no remaining path can satisfy the goal."""
    PARTIAL_DELIVERY = "partial_delivery"
    """Every remaining path exceeds the budget, or a goal failed; the useful partial result
    was delivered."""


OPEN_STATES: Final = frozenset(
    {
        GoalState.CANDIDATE,
        GoalState.READY,
        GoalState.ACTIVE,
        GoalState.SUSPENDED,
        GoalState.BLOCKED,
    }
)
TERMINAL_STATES: Final = frozenset({GoalState.SATISFIED, GoalState.CLOSED})

TRANSITIONS: Final[Mapping[GoalState, frozenset[GoalState]]] = MappingProxyType(
    {
        GoalState.CANDIDATE: frozenset({GoalState.READY, GoalState.CLOSED}),
        # Ready -> Satisfied: a goal woken because its job finished, whose
        # result already passes its completion check, needs no further work.
        # Ready -> Blocked: an external job started alongside foreground work,
        # which keeps the agent; the goal waits on its attempt from the start.
        GoalState.READY: frozenset(
            {GoalState.ACTIVE, GoalState.BLOCKED, GoalState.SATISFIED, GoalState.CLOSED}
        ),
        GoalState.ACTIVE: frozenset(
            {GoalState.SUSPENDED, GoalState.BLOCKED, GoalState.SATISFIED, GoalState.CLOSED}
        ),
        GoalState.SUSPENDED: frozenset({GoalState.READY, GoalState.CLOSED}),
        GoalState.BLOCKED: frozenset({GoalState.READY, GoalState.CLOSED}),
        GoalState.SATISFIED: frozenset(),
        GoalState.CLOSED: frozenset(),
    }
)


class LifecycleError(Exception):
    """Base class for lifecycle violations."""


class ClosureReasonError(LifecycleError):
    """Raised when a closure reason is missing for Closed or given for another state."""


class IllegalTransitionError(LifecycleError):
    def __init__(self, source: GoalState, target: GoalState) -> None:
        super().__init__(f"illegal goal transition {source} -> {target}")
        self.source = source
        self.target = target


def can_transition(source: GoalState, target: GoalState) -> bool:
    return target in TRANSITIONS[source]


def check_closure_reason(state: GoalState, reason: ClosureReason | None) -> None:
    """Require a closure reason exactly when ``state`` is Closed."""
    if state is GoalState.CLOSED and reason is None:
        raise ClosureReasonError("closing a goal requires a closure reason")
    if state is not GoalState.CLOSED and reason is not None:
        raise ClosureReasonError(f"closure reason {reason} given for {state} goal")


def check_transition(
    source: GoalState, target: GoalState, closure_reason: ClosureReason | None = None
) -> None:
    """Validate ``source -> target``.

    Raises ``IllegalTransitionError`` if the move is not in the table, and
    ``ClosureReasonError`` unless a reason is given exactly when closing.
    """
    if not can_transition(source, target):
        raise IllegalTransitionError(source, target)
    check_closure_reason(target, closure_reason)
