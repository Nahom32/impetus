"""Forward-only schema migration runner.

Each migration runs in its own transaction together with the row recording it,
so a failed migration leaves the schema at the previous version.
"""

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from importlib.resources.abc import Traversable

_FILENAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")
_PACKAGE = "impetus.store.sqlite.migrations"

_BOOKKEEPING = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT    NOT NULL,
    checksum   TEXT    NOT NULL,
    applied_at TEXT    NOT NULL
)
"""


class MigrationError(Exception):
    """The database schema cannot be brought to the expected version."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def load_migrations(source: Traversable | None = None) -> tuple[Migration, ...]:
    """Read migrations from ``source`` (the bundled package by default).

    Versions must be numbered 1, 2, 3 ... with no gaps or duplicates.
    """
    directory = source if source is not None else files(_PACKAGE)
    found: list[Migration] = []
    for entry in directory.iterdir():
        match = _FILENAME.match(entry.name)
        if match is None:
            if entry.name.endswith(".sql"):
                raise MigrationError(f"badly named migration {entry.name!r}")
            continue
        found.append(Migration(int(match[1]), match[2], entry.read_text(encoding="utf-8")))
    found.sort(key=lambda m: m.version)
    versions = [m.version for m in found]
    if versions != list(range(1, len(found) + 1)):
        raise MigrationError(f"migration versions must run 1..n without gaps, got {versions}")
    return tuple(found)


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute(_BOOKKEEPING)
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return int(row[0] or 0)


def migrate(
    conn: sqlite3.Connection, migrations: tuple[Migration, ...] | None = None
) -> tuple[int, ...]:
    """Apply pending migrations; return the versions applied.

    Raises ``MigrationError`` if the database is newer than the code, if an
    applied migration's file has changed, or if a migration fails.
    """
    if conn.autocommit is not True:
        raise MigrationError("migrate needs a connection opened with autocommit=True")
    migrations = load_migrations() if migrations is None else migrations
    version = current_version(conn)
    latest = migrations[-1].version if migrations else 0
    if version > latest:
        raise MigrationError(f"database is at version {version}; code knows only {latest}")
    _verify_applied(conn, migrations[:version])

    applied: list[int] = []
    for migration in migrations[version:]:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executescript(migration.sql)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
                (
                    migration.version,
                    migration.name,
                    migration.checksum,
                    datetime.now(UTC).isoformat(),
                ),
            )
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            conn.execute("ROLLBACK")
            raise MigrationError(
                f"migration {migration.version} ({migration.name}) failed: {exc}"
            ) from exc
        applied.append(migration.version)
    return tuple(applied)


def _verify_applied(conn: sqlite3.Connection, migrations: tuple[Migration, ...]) -> None:
    rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
    recorded = {int(r[0]): str(r[1]) for r in rows}
    for migration in migrations:
        if recorded.get(migration.version) != migration.checksum:
            raise MigrationError(
                f"migration {migration.version} ({migration.name}) changed after it was applied"
            )
