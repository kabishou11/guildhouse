"""Schema migrations.

``schema.sql`` always reflects the latest schema and is used for fresh databases.
Existing databases are upgraded step by step using the SQL scripts registered in
``MIGRATIONS`` (resource names inside the ``guildhouse`` package). Every script
must be written so the resulting schema matches ``schema.sql``.
"""

from __future__ import annotations

import sqlite3
from importlib import resources

SCHEMA_VERSION = 10

# version -> package resource file applied when upgrading *to* that version
MIGRATIONS: dict[int, str] = {
    2: "migrations/v2.sql",
    3: "migrations/v3.sql",
    4: "migrations/v4.sql",
    5: "migrations/v5.sql",
    6: "migrations/v6.sql",
    7: "migrations/v7.sql",
    8: "migrations/v8.sql",
    9: "migrations/v9.sql",
    10: "migrations/v10.sql",
}


def _read(resource: str) -> str:
    return resources.files("guildhouse").joinpath(resource).read_text(encoding="utf-8")


def apply_migrations(conn: sqlite3.Connection, current: int, target: int) -> None:
    for version in range(current + 1, target + 1):
        resource = MIGRATIONS.get(version)
        if resource is None:
            raise RuntimeError(
                f"no migration registered for schema version {version}; database is at {current}, code expects {target}"
            )
        conn.executescript(_read(resource))
