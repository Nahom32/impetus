"""The initial schema creates the expected tables and enforces core invariants."""

import sqlite3
from collections.abc import Iterator

import pytest

from impetus.store.sqlite.connection import MEMORY, connect
from impetus.store.sqlite.migrator import current_version, load_migrations, migrate

EXPECTED_TABLES = {
    "objectives",
    "goals",
    "goal_dependencies",
    "checkpoints",
    "evidence",
    "reservations",
    "outstanding_jobs",
    "decisions",
    "events",
    "pending_dispatches",
    "snapshots",
    "cancel_requests",
    "schema_migrations",
}


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    conn = connect(MEMORY)
    migrate(conn)
    conn.execute(
        "INSERT INTO objectives VALUES ('obj', 1, '2026-01-01T00:00:00+00:00', NULL, '{}')"
    )
    yield conn
    conn.close()


def insert_goal(
    conn: sqlite3.Connection,
    goal_id: str,
    *,
    state: str = "candidate",
    dedup_key: str | None = None,
    closure_reason: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO goals VALUES (?, 'obj', ?, ?, 'o', 'c', 'cap', '{}', '[]', '[]', 0, ?, '')",
        (goal_id, state, dedup_key or f"dk_{goal_id}", closure_reason),
    )


def test_all_tables_created(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    assert {r[0] for r in rows} == EXPECTED_TABLES
    assert current_version(conn) == len(load_migrations())


def test_goal_requires_known_objective(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            "INSERT INTO goals VALUES "
            "('g', 'nope', 'candidate', 'dk', 'o', 'c', 'cap', '{}', '[]', '[]', 0, NULL, '')"
        )


def test_closure_reason_exactly_when_closed(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        insert_goal(conn, "g1", state="closed")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        insert_goal(conn, "g2", closure_reason="failed")
    insert_goal(conn, "g3", state="closed", closure_reason="failed")


def test_unknown_state_rejected(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        insert_goal(conn, "g", state="paused")


def test_one_active_goal(conn: sqlite3.Connection) -> None:
    insert_goal(conn, "a", state="active")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        insert_goal(conn, "b", state="active")


def test_one_open_goal_per_dedup_key(conn: sqlite3.Connection) -> None:
    insert_goal(conn, "a", dedup_key="dk")
    insert_goal(conn, "old", dedup_key="dk", state="satisfied")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        insert_goal(conn, "b", dedup_key="dk", state="ready")


def test_goal_cannot_depend_on_itself(conn: sqlite3.Connection) -> None:
    insert_goal(conn, "a")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("INSERT INTO goal_dependencies VALUES ('a', 'a')")


def test_job_outstanding_on_one_goal(conn: sqlite3.Connection) -> None:
    insert_goal(conn, "a")
    insert_goal(conn, "b")
    conn.execute("INSERT INTO outstanding_jobs VALUES ('job', 'a')")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        conn.execute("INSERT INTO outstanding_jobs VALUES ('job', 'b')")


def test_child_rows_cascade_with_goal(conn: sqlite3.Connection) -> None:
    insert_goal(conn, "a")
    conn.execute("INSERT INTO reservations VALUES ('a', '{}')")
    conn.execute("DELETE FROM goals WHERE id = 'a'")
    assert conn.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0


def test_json_columns_validated(conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute(
            "INSERT INTO objectives VALUES ('o2', 1, '2026-01-01T00:00:00+00:00', NULL, 'nope')"
        )


def test_event_attempts_backfilled() -> None:
    conn = connect(MEMORY)
    try:
        migrations = load_migrations()
        migrate(conn, migrations[:1])
        conn.executemany(
            "INSERT INTO events (id, kind, occurred_at, recorded_at, body)"
            " VALUES (?, ?, '', '', ?)",
            [
                ("e1", "outcome", '{"outcome": {"attempt_id": "g/attempt-1"}}'),
                ("e2", "observation", '{"outcome": null}'),
            ],
        )
        migrate(conn, migrations)
        rows = conn.execute("SELECT id, attempt_id FROM events ORDER BY seq").fetchall()
        assert [tuple(r) for r in rows] == [("e1", "g/attempt-1"), ("e2", None)]
    finally:
        conn.close()
