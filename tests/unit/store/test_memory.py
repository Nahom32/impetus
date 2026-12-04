"""Memory-store specifics. Behaviour shared with SQLite lives in tests/contract."""

import pytest

from impetus.core.clock import ManualClock
from impetus.core.lifecycle import GoalState, IllegalTransitionError
from impetus.core.protocols import GoalStore, StoreError, UnitOfWork
from impetus.store.memory import MemoryGoalStore
from tests.factories import NOW, goal, objective


def make_store() -> MemoryGoalStore:
    return MemoryGoalStore(clock=ManualClock(NOW))


def test_conforms_to_protocols() -> None:
    store: GoalStore = make_store()
    assert isinstance(store, GoalStore)
    with store.transaction() as uow:
        assert isinstance(uow, UnitOfWork)


def test_commit_persists_writes() -> None:
    store = make_store()
    with store.transaction() as uow:
        uow.save_objective(objective())
        uow.save_goal(goal("a"))
    assert set(store.snapshot().goals) == {"a"}


def _fail_midway(store: MemoryGoalStore) -> None:
    with store.transaction() as uow:
        uow.save_objective(objective())
        raise RuntimeError("boom")


def test_exception_rolls_back() -> None:
    store = make_store()
    with pytest.raises(RuntimeError):
        _fail_midway(store)
    assert not store.snapshot().objectives


def test_rejected_write_leaves_store_unchanged() -> None:
    store = make_store()
    with store.transaction() as uow:
        uow.save_objective(objective())
        uow.save_goal(goal("a"))
    with pytest.raises(IllegalTransitionError), store.transaction() as uow:
        uow.save_goal(goal("a", GoalState.SATISFIED))
    assert store.snapshot().goal(goal("a").id).state is GoalState.CANDIDATE


def test_nested_transactions_refused() -> None:
    store = make_store()
    with store.transaction(), pytest.raises(StoreError, match="nested"):
        store.transaction().__enter__()


def test_unit_of_work_unusable_after_exit() -> None:
    store = make_store()
    with store.transaction() as uow:
        pass
    with pytest.raises(StoreError, match="ended"):
        uow.snapshot()
