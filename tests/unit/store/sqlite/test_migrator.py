import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from impetus.store.sqlite.connection import MEMORY, connect
from impetus.store.sqlite.migrator import (
    Migration,
    MigrationError,
    current_version,
    load_migrations,
    migrate,
)


def write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


def tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {r[0] for r in rows}


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    conn = connect(MEMORY)
    yield conn
    conn.close()


class TestLoad:
    def test_loads_in_version_order(self, tmp_path: Path) -> None:
        write(tmp_path, "0002_second.sql", "CREATE TABLE b (x);")
        write(tmp_path, "0001_first.sql", "CREATE TABLE a (x);")
        write(tmp_path, "README.md", "ignored")
        assert [(m.version, m.name) for m in load_migrations(tmp_path)] == [
            (1, "first"),
            (2, "second"),
        ]

    def test_gap_rejected(self, tmp_path: Path) -> None:
        write(tmp_path, "0001_first.sql", "")
        write(tmp_path, "0003_third.sql", "")
        with pytest.raises(MigrationError, match="without gaps"):
            load_migrations(tmp_path)

    def test_bad_name_rejected(self, tmp_path: Path) -> None:
        write(tmp_path, "1_first.sql", "")
        with pytest.raises(MigrationError, match="badly named"):
            load_migrations(tmp_path)

    def test_bundled_migrations_load(self) -> None:
        assert all(m.version == i for i, m in enumerate(load_migrations(), start=1))


class TestMigrate:
    def test_applies_pending_once(self, conn: sqlite3.Connection) -> None:
        migrations = (
            Migration(1, "a", "CREATE TABLE a (x);"),
            Migration(2, "b", "CREATE TABLE b (x);"),
        )
        assert migrate(conn, migrations[:1]) == (1,)
        assert migrate(conn, migrations) == (2,)
        assert migrate(conn, migrations) == ()
        assert current_version(conn) == 2
        assert {"a", "b"} <= tables(conn)

    def test_failed_migration_rolls_back(self, conn: sqlite3.Connection) -> None:
        migrations = (
            Migration(1, "a", "CREATE TABLE a (x);"),
            Migration(2, "broken", "CREATE TABLE b (x); INSERT INTO missing VALUES (1);"),
        )
        with pytest.raises(MigrationError, match="broken"):
            migrate(conn, migrations)
        assert current_version(conn) == 1
        assert "b" not in tables(conn)
        assert not conn.in_transaction

    def test_database_newer_than_code(self, conn: sqlite3.Connection) -> None:
        migrate(conn, (Migration(1, "a", "CREATE TABLE a (x);"),))
        with pytest.raises(MigrationError, match="code knows only 0"):
            migrate(conn, ())

    def test_edited_migration_detected(self, conn: sqlite3.Connection) -> None:
        migrate(conn, (Migration(1, "a", "CREATE TABLE a (x);"),))
        with pytest.raises(MigrationError, match="changed after it was applied"):
            migrate(conn, (Migration(1, "a", "CREATE TABLE a (y);"),))

    def test_requires_explicit_transaction_control(self) -> None:
        legacy = sqlite3.connect(MEMORY)
        with pytest.raises(MigrationError, match="autocommit"):
            migrate(legacy, ())
        legacy.close()


def test_file_database_uses_wal(tmp_path: Path) -> None:
    conn = connect(tmp_path / "impetus.db")
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        conn.close()
