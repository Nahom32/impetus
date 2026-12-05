"""Exhaustive lifecycle check: every (source, target) pair, at both layers.

``EXPECTED`` is transcribed from the goal lifecycle table in the design doc,
independently of ``TRANSITIONS``, so a change to either is caught here.
"""

from itertools import product

import pytest

from impetus.core.lifecycle import (
    TRANSITIONS,
    ClosureReason,
    GoalState,
    IllegalTransitionError,
    can_transition,
    check_transition,
)
from tests.factories import goal, state_requirements

C, R, A, SU, B, SA, CL = (
    GoalState.CANDIDATE,
    GoalState.READY,
    GoalState.ACTIVE,
    GoalState.SUSPENDED,
    GoalState.BLOCKED,
    GoalState.SATISFIED,
    GoalState.CLOSED,
)

EXPECTED: frozenset[tuple[GoalState, GoalState]] = frozenset(
    {
        (C, R),  # core admits the proposal; prerequisites available
        (R, A),  # arbiter selects it; allowance reserved
        (A, SU),  # more valuable work warrants interruption
        (SU, R),  # resumption condition met
        (A, B),  # progress requires an external event
        (B, R),  # the job or dependency it waited on arrived
        (A, SA),  # evidence passes the completion check
        (R, SA),  # woken by its finished job, whose result already passes (beyond the doc's table)
        (R, B),  # an external job started alongside foreground work (beyond the doc's table)
        # any open state -> Closed
        (C, CL),
        (R, CL),
        (A, CL),
        (SU, CL),
        (B, CL),
    }
)

ALL_PAIRS = list(product(GoalState, repeat=2))
LEGAL = [pair for pair in ALL_PAIRS if pair in EXPECTED]
ILLEGAL = [pair for pair in ALL_PAIRS if pair not in EXPECTED]


def _ids(pair: tuple[GoalState, GoalState]) -> str:
    return f"{pair[0]}->{pair[1]}"


def _reason(target: GoalState) -> ClosureReason | None:
    return ClosureReason.FAILED if target is CL else None


def test_table_matches_design_doc() -> None:
    actual = {(s, t) for s, targets in TRANSITIONS.items() for t in targets}
    assert actual == EXPECTED


def test_pair_counts() -> None:
    assert len(LEGAL) == 14
    assert len(ILLEGAL) == len(GoalState) ** 2 - 14


@pytest.mark.parametrize(("source", "target"), LEGAL, ids=_ids)
def test_legal_transition_passes(source: GoalState, target: GoalState) -> None:
    assert can_transition(source, target)
    check_transition(source, target, _reason(target))


@pytest.mark.parametrize(("source", "target"), ILLEGAL, ids=_ids)
def test_illegal_transition_raises(source: GoalState, target: GoalState) -> None:
    assert not can_transition(source, target)
    with pytest.raises(IllegalTransitionError):
        check_transition(source, target, _reason(target))


@pytest.mark.parametrize(("source", "target"), LEGAL, ids=_ids)
def test_goal_legal_transition(source: GoalState, target: GoalState) -> None:
    start = goal(state=source)
    reqs = state_requirements(start.id, target)
    reason = reqs.pop("closure_reason", None)
    moved = start.transition(target, closure_reason=reason, **reqs)
    assert moved.state is target
    assert start.state is source


@pytest.mark.parametrize(("source", "target"), ILLEGAL, ids=_ids)
def test_goal_illegal_transition(source: GoalState, target: GoalState) -> None:
    start = goal(state=source)
    reqs = state_requirements(start.id, target)
    reason = reqs.pop("closure_reason", None)
    with pytest.raises(IllegalTransitionError):
        start.transition(target, closure_reason=reason, **reqs)


def test_goal_walks_full_suspend_and_block_cycle() -> None:
    g = goal(state=R)
    for target in (A, SU, R, A, B, R, A, SA):
        reqs = state_requirements(g.id, target)
        g = g.transition(target, **reqs)
    assert g.state is SA
