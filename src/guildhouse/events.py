from __future__ import annotations

import sqlite3
from typing import Any

from .util import jdump, jload, now_iso, truncate


def append_event(
    conn: sqlite3.Connection,
    session_id: str,
    event_type: str,
    payload: dict[str, Any] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Append an event with gap-free per-session and per-run sequence numbers.

    Must be called inside the same write transaction as the state change it
    describes. Readers only ever observe committed rows.
    """
    row = conn.execute(
        "UPDATE sessions SET next_seq = next_seq + 1 WHERE id = ? RETURNING next_seq",
        (session_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"unknown session {session_id}")
    session_seq = row["next_seq"] - 1
    run_seq = 0
    if run_id is not None:
        rr = conn.execute(
            "SELECT COALESCE(MAX(run_seq), 0) + 1 AS n FROM events WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        run_seq = rr["n"]
    ts = now_iso()
    payload_json = jdump(payload or {})
    cur = conn.execute(
        "INSERT INTO events (session_id, session_seq, run_id, run_seq, type, payload, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (session_id, session_seq, run_id, run_seq, event_type, payload_json, ts),
    )
    return {
        "id": cur.lastrowid,
        "session_id": session_id,
        "session_seq": session_seq,
        "run_id": run_id,
        "run_seq": run_seq,
        "type": event_type,
        "payload": payload or {},
        "ts": ts,
    }


def format_event(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    d["payload"] = jload(d.get("payload"), {})
    return d


def list_session_events(
    conn: sqlite3.Connection,
    session_id: str,
    after_seq: int = 0,
    limit: int = 500,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM events WHERE session_id = ? AND session_seq > ? ORDER BY session_seq ASC LIMIT ?",
        (session_id, after_seq, limit),
    ).fetchall()
    return [format_event(r) for r in rows]


def tail_session_events(conn: sqlite3.Connection, session_id: str, limit: int = 2000) -> list[dict[str, Any]]:
    """Return the most recent ``limit`` events in ascending sequence order."""
    rows = conn.execute(
        "SELECT * FROM events WHERE session_id = ? ORDER BY session_seq DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return [format_event(r) for r in reversed(rows)]


def count_session_events(conn: sqlite3.Connection, session_id: str) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM events WHERE session_id = ?", (session_id,)).fetchone()
    return int(row["n"] or 0)


def list_run_events(conn: sqlite3.Connection, run_id: str, after_seq: int = 0) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM events WHERE run_id = ? AND run_seq > ? ORDER BY run_seq ASC",
        (run_id, after_seq),
    ).fetchall()
    return [format_event(r) for r in rows]


def last_session_seq(conn: sqlite3.Connection, session_id: str) -> int:
    row = conn.execute("SELECT next_seq FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return int(row["next_seq"]) - 1 if row else 0


def preview_text(text: str | None, limit: int = 240) -> str:
    return truncate(text or "", limit)
