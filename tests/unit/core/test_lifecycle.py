from itertools import pairwise

import pytest

from impetus.core.lifecycle import (
    OPEN_STATES,
    TERMINAL_STATES,
    TRANSITIONS,
    ClosureReason,
    ClosureReasonError,
    GoalState,
    IllegalTransitionError,
    can_transition,
    check_transition,
)


def test_every_state_has_a_transition_entry() -> None:
    assert set(TRANSITIONS) == set(GoalState)


def test_open_and_terminal_partition_states() -> None:
    assert set(GoalState) == OPEN_STATES | TERMINAL_STATES
    assert not OPEN_STATES & TERMINAL_STATES


def test_terminal_states_have_no_exits() -> None:
    assert all(not TRANSITIONS[state] for state in TERMINAL_STATES)


def test_happy_path() -> None:
    path = [GoalState.CANDIDATE, GoalState.READY, GoalState.ACTIVE, GoalState.SATISFIED]
    for source, target in pairwise(path):
        check_transition(source, target)


def test_illegal_transition_raises_with_states() -> None:
    with pytest.raises(IllegalTransitionError) as exc:
        check_transition(GoalState.CANDIDATE, GoalState.ACTIVE)
    assert exc.value.source is GoalState.CANDIDATE
    assert exc.value.target is GoalState.ACTIVE
    assert not can_transition(GoalState.CANDIDATE, GoalState.ACTIVE)


def test_transition_table_is_read_only() -> None:
    with pytest.raises(TypeError):
        TRANSITIONS[GoalState.CLOSED] = frozenset({GoalState.READY})  # type: ignore[index]


@pytest.mark.parametrize("reason", list(ClosureReason))
@pytest.mark.parametrize("source", sorted(OPEN_STATES))
def test_any_open_state_can_close_with_reason(source: GoalState, reason: ClosureReason) -> None:
    check_transition(source, GoalState.CLOSED, reason)


def test_closing_without_reason_raises() -> None:
    with pytest.raises(ClosureReasonError, match="requires a closure reason"):
        check_transition(GoalState.ACTIVE, GoalState.CLOSED)


def test_reason_for_non_closed_target_raises() -> None:
    with pytest.raises(ClosureReasonError, match="given for satisfied"):
        check_transition(GoalState.ACTIVE, GoalState.SATISFIED, ClosureReason.FAILED)


def test_illegal_move_is_reported_before_reason() -> None:
    with pytest.raises(IllegalTransitionError):
        check_transition(GoalState.SATISFIED, GoalState.CLOSED, ClosureReason.CANCELLED)
