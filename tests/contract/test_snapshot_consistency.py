"""A unit of work's snapshot is consistent: it sees its own writes and nothing else."""

import pytest

from impetus.core.ids import GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore, StoreError
from tests.factories import goal, objective

A = GoalId("a")


def seed(store: GoalStore) -> None:
    with store.transaction() as uow:
        uow.save_objective(objective())
        uow.save_goal(goal("a"))


def test_reads_its_own_writes(store: GoalStore) -> None:
    with store.transaction() as uow:
        uow.save_objective(objective())
        assert set(uow.snapshot().objectives) == {objective().id}
        uow.save_goal(goal("a"))
        assert uow.snapshot().goal(A).state is GoalState.CANDIDATE
        uow.save_goal(goal("a", GoalState.READY))
        assert uow.snapshot().goal(A).state is GoalState.READY


def test_earlier_snapshot_is_unaffected_by_later_writes(store: GoalStore) -> None:
    seed(store)
    with store.transaction() as uow:
        before = uow.snapshot()
        uow.save_goal(goal("a", GoalState.READY))
        assert before.goal(A).state is GoalState.CANDIDATE
        assert uow.snapshot().goal(A).state is GoalState.READY


def test_committed_snapshot_is_unaffected_by_commit(store: GoalStore) -> None:
    seed(store)
    before = store.snapshot()
    with store.transaction() as uow:
        uow.save_goal(goal("a", GoalState.READY))
    assert before.goal(A).state is GoalState.CANDIDATE
    assert store.snapshot().goal(A).state is GoalState.READY


def _write_then_fail(store: GoalStore) -> None:
    with store.transaction() as uow:
        uow.save_goal(goal("a", GoalState.READY))
        uow.save_objective(objective(id=ObjectiveId("obj_extra")))
        raise RuntimeError("abort")


def test_rolled_back_writes_are_invisible(store: GoalStore) -> None:
    seed(store)
    with pytest.raises(RuntimeError):
        _write_then_fail(store)
    snapshot = store.snapshot()
    assert snapshot.goal(A).state is GoalState.CANDIDATE
    assert set(snapshot.objectives) == {objective().id}
    with store.transaction() as uow:
        assert uow.snapshot().goal(A).state is GoalState.CANDIDATE


def _advance_then_break_a_rule(store: GoalStore) -> None:
    with store.transaction() as uow:
        uow.save_goal(goal("a", GoalState.READY))
        uow.save_goal(goal("b", GoalState.ACTIVE))  # new goals must be candidates


def test_refused_write_rolls_back_whole_transaction(store: GoalStore) -> None:
    seed(store)
    with pytest.raises(StoreError):
        _advance_then_break_a_rule(store)
    assert store.snapshot().goal(A).state is GoalState.CANDIDATE


def test_store_reads_refused_inside_transaction(store: GoalStore) -> None:
    with store.transaction():
        with pytest.raises(StoreError, match="unit of work"):
            store.snapshot()
        with pytest.raises(StoreError, match="unit of work"):
            store.pending_dispatches()
        with pytest.raises(StoreError, match="unit of work"):
            store.decisions()


def test_store_reads_allowed_after_transaction(store: GoalStore) -> None:
    seed(store)
    assert set(store.snapshot().goals) == {A}
