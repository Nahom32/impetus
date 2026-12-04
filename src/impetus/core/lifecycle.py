"""Goal lifecycle: states and the legal transitions between them.

    Candidate -> Ready -> Active -> Satisfied
                   ^        |
                   |        +-> Suspended -+
                   |        +-> Blocked ---+--> Ready
    any open state -> Closed

Satisfied and Closed are terminal.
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
        GoalState.READY: frozenset({GoalState.ACTIVE, GoalState.CLOSED}),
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


class IllegalTransitionError(LifecycleError):
    def __init__(self, source: GoalState, target: GoalState) -> None:
        super().__init__(f"illegal goal transition {source} -> {target}")
        self.source = source
        self.target = target


def can_transition(source: GoalState, target: GoalState) -> bool:
    return target in TRANSITIONS[source]


def check_transition(source: GoalState, target: GoalState) -> None:
    """Raise ``IllegalTransitionError`` unless ``source -> target`` is legal."""
    if not can_transition(source, target):
        raise IllegalTransitionError(source, target)
