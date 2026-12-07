"""SQLite-store specifics: durability across connections and crash behaviour.

Behaviour shared with the memory store lives in tests/contract.
"""

from pathlib import Path
from typing import Any

from impetus.core.budget import Allowance, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, DecisionId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Checkpoint,
    Decision,
    DecisionAction,
    DispatchRequest,
    WakeAt,
    WakeOnJob,
)
from impetus.store.sqlite.connection import connect
from impetus.store.sqlite.migrator import load_migrations, migrate
from impetus.store.sqlite.store import SQLiteGoalStore
from tests.factories import JOB, NOW, OBJ, evidence, goal, objective, proposal


def open_store(path: Path) -> SQLiteGoalStore:
    return SQLiteGoalStore(path, clock=ManualClock(NOW))


def test_rich_goal_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    gid = GoalId("goal_a")
    details: dict[str, Any] = {
        "dependencies": frozenset({GoalId("dep")}),
        "evidence": (evidence("first"), evidence("second", data={"k": [1, 2]})),
        "unlocks": frozenset({"report"}),
    }
    with open_store(path) as store, store.transaction() as uow:
        uow.save_objective(objective())
        uow.save_goal(goal("dep"))
        uow.save_goal(goal("goal_a", **details))
        uow.save_goal(goal("goal_a", GoalState.READY, **details))

    with open_store(path) as store, store.transaction() as uow:
        active = (
            uow.snapshot()
            .goal(gid)
            .transition(
                GoalState.ACTIVE,
                allowance=Allowance(goal_id=gid, amount=Usage(gpu_hours=2)),
                outstanding_jobs=frozenset({JOB}),
                attempts=1,
            )
        )
        uow.save_goal(active)
        suspended = active.transition(
            GoalState.SUSPENDED,
            checkpoint=Checkpoint(summary="half done", saved_at=NOW, data={"step": 3}),
            wake_conditions=(WakeOnJob(JOB), WakeAt(NOW)),
        )
        uow.save_goal(suspended)

    with open_store(path) as store:
        assert store.snapshot().goal(gid) == suspended


def test_uncommitted_work_is_lost_on_crash(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    crashed = open_store(path)
    transaction = crashed.transaction()
    transaction.__enter__().save_objective(objective())
    crashed.close()  # the process dies mid-transaction
    del transaction

    with open_store(path) as store:
        assert not store.snapshot().objectives


def test_pending_dispatch_survives_restart(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    gid = GoalId("goal_a")
    request = DispatchRequest(
        attempt_id=AttemptId("goal_a/attempt-1"),
        goal_id=gid,
        decision_id=DecisionId("dec_1"),
        allowance=Allowance(goal_id=gid, amount=Usage(gpu_hours=1)),
        requested_at=NOW,
    )
    with open_store(path) as store, store.transaction() as uow:
        uow.save_objective(objective())
        uow.save_goal(goal("goal_a"))
        uow.record_decision(
            Decision(
                id=DecisionId("dec_1"),
                trigger=EventId("evt_1"),
                action=DecisionAction.DISPATCH,
                rationale="validate while waiting",
                decided_at=NOW,
                budgets={OBJ: objective().budget},
                goal_id=gid,
            )
        )
        uow.enqueue_dispatch(request)
    # crash before the executor accepted it
    with open_store(path) as store:
        assert store.pending_dispatches() == [request]
        assert store.decisions()[0].goal_id == gid


def test_reopening_does_not_reapply_migrations(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    open_store(path).close()
    with open_store(path) as store:
        assert store.snapshot().goals == {}


def test_in_memory_database() -> None:
    with SQLiteGoalStore() as store, store.transaction() as uow:
        uow.save_objective(objective())
        assert OBJ in uow.snapshot().objectives


def test_other_connections_see_only_committed_state(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    with open_store(path) as writer, open_store(path) as reader:
        with writer.transaction() as uow:
            uow.save_objective(objective())
            uow.save_goal(goal("a"))
        with writer.transaction() as uow:
            uow.save_goal(goal("a", GoalState.READY))
            assert reader.snapshot().goal(GoalId("a")).state is GoalState.CANDIDATE
        assert reader.snapshot().goal(GoalId("a")).state is GoalState.READY


def test_a_decision_keeps_the_proposals_it_was_made_from(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    considered = (proposal("validate finished runs"), proposal("recheck the comparison"))
    with open_store(path) as store, store.transaction() as uow:
        uow.save_objective(objective())
        uow.record_decision(
            Decision(
                id=DecisionId("dec_1"),
                trigger=EventId("evt_1"),
                action=DecisionAction.WAIT,
                rationale="waiting on the runs",
                decided_at=NOW,
                budgets={OBJ: objective().budget},
                proposals=considered,
            )
        )
    with open_store(path) as store:
        assert store.decisions()[0].proposals == considered


def test_decisions_recorded_before_proposals_were_kept_have_none(tmp_path: Path) -> None:
    path = tmp_path / "impetus.db"
    conn = connect(path)
    migrate(conn, load_migrations()[:4])  # the schema before decisions kept proposals
    conn.execute(
        "INSERT INTO decisions (id, trigger_id, action, decided_at, rationale, budgets,"
        " alternatives) VALUES ('dec_1', 'evt_1', 'wait', ?, 'waiting', '{}', '[]')",
        (NOW.isoformat(),),
    )
    conn.close()
    with open_store(path) as store:
        [old] = store.decisions()
        assert old.proposals == ()
