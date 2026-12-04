from collections.abc import Callable

import pytest

from impetus.core.ids import (
    GoalId,
    ObjectiveId,
    attempt_id,
    dedup_key,
    new_decision_id,
    new_event_id,
    new_goal_id,
    new_objective_id,
    normalize_outcome,
)


@pytest.mark.parametrize(
    ("factory", "prefix"),
    [
        (new_event_id, "evt_"),
        (new_objective_id, "obj_"),
        (new_goal_id, "goal_"),
        (new_decision_id, "dec_"),
    ],
)
def test_random_ids_are_prefixed_and_unique(factory: Callable[[], str], prefix: str) -> None:
    ids = {factory() for _ in range(100)}
    assert len(ids) == 100
    assert all(i.startswith(prefix) for i in ids)


def test_attempt_id_is_deterministic() -> None:
    goal = GoalId("goal_x")
    assert attempt_id(goal, 1) == attempt_id(goal, 1) == "goal_x/attempt-1"
    assert attempt_id(goal, 2) != attempt_id(goal, 1)


@pytest.mark.parametrize("attempt", [0, -1])
def test_attempt_id_rejects_non_positive(attempt: int) -> None:
    with pytest.raises(ValueError, match="start at 1"):
        attempt_id(GoalId("goal_x"), attempt)


def test_normalize_outcome() -> None:
    assert normalize_outcome("  Validate\tthe\n Results ") == "validate the results"


def test_dedup_key_merges_equivalent_outcomes() -> None:
    obj = ObjectiveId("obj_1")
    assert dedup_key(obj, "Validate results") == dedup_key(obj, "  validate   RESULTS")


def test_dedup_key_separates_objectives_and_outcomes() -> None:
    a, b = ObjectiveId("obj_a"), ObjectiveId("obj_b")
    assert dedup_key(a, "x") != dedup_key(b, "x")
    assert dedup_key(a, "x") != dedup_key(a, "y")


def test_dedup_key_rejects_empty_outcome() -> None:
    with pytest.raises(ValueError, match="empty"):
        dedup_key(ObjectiveId("obj_a"), "   ")
