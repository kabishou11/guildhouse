from __future__ import annotations

import sqlite3
from typing import Any

from .util import canonical_json, jdump, jload, now_iso, sha256_hex

GENESIS_HASH = "0" * 64


def _entry_hash(prev_hash: str, entry: dict[str, Any]) -> str:
    body = {
        "seq": entry["seq"],
        "ts": entry["ts"],
        "actor": entry["actor"],
        "action": entry["action"],
        "subject_type": entry["subject_type"],
        "subject_id": entry["subject_id"],
        "session_id": entry["session_id"],
        "data": entry["data"],
    }
    return sha256_hex(prev_hash + "\n" + canonical_json(body))


def append_audit(
    conn: sqlite3.Connection,
    actor: str,
    action: str,
    subject_type: str = "",
    subject_id: str = "",
    data: dict[str, Any] | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Append a hash-chained audit entry. Must run inside a write transaction."""
    last = conn.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    seq = (last["seq"] + 1) if last else 1
    prev_hash = last["hash"] if last else GENESIS_HASH
    entry = {
        "seq": seq,
        "ts": now_iso(),
        "actor": actor,
        "action": action,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "session_id": session_id,
        "data": data or {},
    }
    digest = _entry_hash(prev_hash, entry)
    conn.execute(
        """INSERT INTO audit_log (seq, ts, actor, action, subject_type, subject_id, session_id, data, prev_hash, hash)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            entry["seq"],
            entry["ts"],
            entry["actor"],
            entry["action"],
            entry["subject_type"],
            entry["subject_id"],
            entry["session_id"],
            jdump(entry["data"]),
            prev_hash,
            digest,
        ),
    )
    entry["prev_hash"] = prev_hash
    entry["hash"] = digest
    return entry


def verify_chain(conn: sqlite3.Connection, limit: int | None = None) -> dict[str, Any]:
    """Recompute the audit chain and report the first broken link, if any."""
    sql = "SELECT * FROM audit_log ORDER BY seq ASC"
    params: tuple = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    rows = conn.execute(sql, params).fetchall()
    prev = GENESIS_HASH
    expected_seq = 1
    for row in rows:
        if row["seq"] != expected_seq:
            return {
                "ok": False,
                "checked": expected_seq - 1,
                "error": f"sequence gap: expected {expected_seq}, found {row['seq']}",
                "broken_seq": row["seq"],
            }
        entry = {
            "seq": row["seq"],
            "ts": row["ts"],
            "actor": row["actor"],
            "action": row["action"],
            "subject_type": row["subject_type"],
            "subject_id": row["subject_id"],
            "session_id": row["session_id"],
            "data": jload(row["data"], {}),
        }
        if row["prev_hash"] != prev:
            return {
                "ok": False,
                "checked": expected_seq - 1,
                "error": f"prev_hash mismatch at seq {row['seq']}",
                "broken_seq": row["seq"],
            }
        digest = _entry_hash(prev, entry)
        if digest != row["hash"]:
            return {
                "ok": False,
                "checked": expected_seq - 1,
                "error": f"hash mismatch at seq {row['seq']}",
                "broken_seq": row["seq"],
            }
        prev = row["hash"]
        expected_seq += 1
    return {"ok": True, "checked": len(rows), "head_hash": prev}


def list_audit(conn: sqlite3.Connection, limit: int = 100, after_seq: int = 0) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM audit_log WHERE seq > ? ORDER BY seq DESC LIMIT ?",
        (after_seq, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["data"] = jload(d["data"], {})
        out.append(d)
    return out


def export_audit_ndjson(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT * FROM audit_log ORDER BY seq ASC").fetchall()
    lines = []
    for r in rows:
        d = dict(r)
        d["data"] = jload(d["data"], {})
        lines.append(jdump(d))
    return "\n".join(lines) + ("\n" if lines else "")
