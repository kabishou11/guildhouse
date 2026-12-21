from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .migrations import SCHEMA_VERSION, apply_migrations


class SchemaVersionError(RuntimeError):
    """The database was written by a newer Guildhouse than this code supports."""


class Database:
    """SQLite with one logical writer.

    All mutations go through short ``with db.write() as conn`` blocks guarded by a
    process-local lock plus ``BEGIN IMMEDIATE``. Reads use the same per-thread
    connection in autocommit mode (WAL lets readers proceed during writes).
    Never hold a write transaction across a network, model, or tool call.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._conns_lock = threading.Lock()
        self._memory_conn: sqlite3.Connection | None = None
        self._init_schema()

    # -- connections -----------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        if str(self.path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
        with self._conns_lock:
            self._conns.append(conn)
        return conn

    def _conn(self) -> sqlite3.Connection:
        if str(self.path) == ":memory:":
            if self._memory_conn is None:
                self._memory_conn = self._connect()
            return self._memory_conn
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        with self._write_lock:
            conn = self._conn()
            current = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if current > SCHEMA_VERSION:
                raise SchemaVersionError(
                    f"database schema version {current} is newer than this Guildhouse release supports ({SCHEMA_VERSION}); "
                    "upgrade Guildhouse before opening this data directory"
                )
            if current == 0:
                # Fresh database. schema.sql is the latest schema; guard against a
                # partially initialised file that already contains tables.
                tables = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]
                if tables > 0:
                    raise SchemaVersionError(
                        "database has tables but no schema version; refusing to guess (back it up and inspect manually)"
                    )
                conn.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            else:
                if current < SCHEMA_VERSION:
                    apply_migrations(conn, current, SCHEMA_VERSION)
                # Idempotent safety net: create anything a migration may have missed.
                conn.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Run one atomic write transaction. Blocks other writers; never hold across I/O."""
        with self._write_lock:
            conn = self._conn()
            if conn.in_transaction:
                # Re-entrant write from the same logical flow: join the outer transaction.
                yield conn
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()

    def read(self) -> sqlite3.Connection:
        return self._conn()

    def fetchone(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        return self.read().execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        return list(self.read().execute(sql, params).fetchall())

    def close(self) -> None:
        with self._conns_lock:
            for conn in self._conns:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._conns.clear()
        self._memory_conn = None
        if hasattr(self._local, "conn"):
            del self._local.conn


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None
