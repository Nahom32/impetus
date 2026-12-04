"""Opening SQLite connections with the settings the store relies on."""

import sqlite3
from pathlib import Path

MEMORY = ":memory:"


def connect(path: str | Path) -> sqlite3.Connection:
    """Open ``path`` with explicit transaction control and integrity checks on.

    ``autocommit=True`` hands transaction control to the caller: nothing is
    wrapped in an implicit transaction, so ``BEGIN``/``COMMIT`` mean what they say.
    """
    conn = sqlite3.connect(path, autocommit=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(path) != MEMORY:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn
