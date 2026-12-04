"""Shared fixtures. `store` runs a test once against every GoalStore implementation."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from impetus.core.clock import ManualClock
from impetus.core.protocols import GoalStore
from impetus.store.memory import MemoryGoalStore
from impetus.store.sqlite.store import SQLiteGoalStore
from tests.factories import NOW


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(NOW)


@pytest.fixture(params=["memory", "sqlite"])
def store(
    request: pytest.FixtureRequest, tmp_path: Path, clock: ManualClock
) -> Iterator[GoalStore]:
    if request.param == "memory":
        yield MemoryGoalStore(clock=clock)
    else:
        sqlite_store = SQLiteGoalStore(tmp_path / "impetus.db", clock=clock)
        yield sqlite_store
        sqlite_store.close()
