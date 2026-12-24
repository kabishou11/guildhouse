"""Scoped gateway API keys for the model-shaped ingress.

The owner token is full admin (REST API, WebUI, CLI, and the /v1 gateway). Gateway
keys (``ghk_…``) are accepted **only** on the model-shaped /v1 routes and carry
per-key limits: allowed agents, a per-call budget ceiling and a wait ceiling. Only a
SHA-256 hash of each key is stored; the secret is shown once at creation.
"""

from __future__ import annotations

import hashlib
import math
import re
import secrets
import sqlite3
import time
from typing import Any

from .audit import append_audit
from .db import Database
from .service import BadRequest, Conflict, NotFound
from .util import jdump, jload, make_id, now_iso

KEY_PREFIX = "ghk_"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
MAX_WAIT_CAP_S = 600.0


def hash_key(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _clean_name(value: Any) -> str:
    if not isinstance(value, str) or not NAME_RE.match(value.strip()):
        raise BadRequest("name must be 2-40 characters: lowercase letters, digits, '-' or '_' (starting with a letter or digit)")
    return value.strip()


def _clean_allowed_agents(conn: sqlite3.Connection, value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise BadRequest("allowed_agents must be a list of agent names or ids")
    if len(value) > 50:
        raise BadRequest("allowed_agents can list at most 50 agents")
    names: list[str] = []
    for ref in value:
        cleaned = ref.strip()
        if not cleaned:
            continue
        row = conn.execute("SELECT name FROM agents WHERE id = ? OR name = ?", (cleaned, cleaned)).fetchone()
        if row is None:
            raise NotFound(f"agent {cleaned!r} not found")
        if row["name"] not in names:
            names.append(row["name"])
    return names


def _clean_rpm(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 600:
        raise BadRequest("rate_limit_rpm must be an integer between 1 and 600, or null")
    return value


def _clean_limit(value: Any, name: str, *, maximum: float | None = None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadRequest(f"{name} must be a number or null")
    number = float(value)
    if not math.isfinite(number) or number <= 0 or (maximum is not None and number > maximum):
        bound = f"between 0 and {maximum}" if maximum is not None else "positive"
        raise BadRequest(f"{name} must be a finite {bound} number")
    return number


class KeyRateLimiter:
    """In-process sliding-window limiter per gateway key (best-effort; resets on restart)."""

    def __init__(self, window_s: float = 60.0):
        self.window_s = window_s
        self._hits: dict[str, list[float]] = {}

    def allow(self, key_id: str, rpm: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if len(self._hits) > 4096:
            for existing in list(self._hits):
                if not any(now - t < self.window_s for t in self._hits[existing]):
                    self._hits.pop(existing, None)
        hits = [t for t in self._hits.get(key_id, []) if now - t < self.window_s]
        if len(hits) >= rpm:
            self._hits[key_id] = hits
            return False
        hits.append(now)
        self._hits[key_id] = hits
        return True

    def retry_after(self, key_id: str, now: float | None = None) -> float:
        """Seconds until the oldest hit leaves the window (0 when the key is free)."""
        now = time.monotonic() if now is None else now
        hits = [t for t in self._hits.get(key_id, []) if now - t < self.window_s]
        if not hits:
            return 0.0
        return max(0.0, self.window_s - (now - hits[0]))


def record_gateway_call(
    conn: sqlite3.Connection,
    *,
    key_id: str | None,
    key_name: str,
    caller: str,
    agent_id: str,
    run_id: str,
    session_id: str,
    thread_key: str | None,
) -> str:
    """Insert one gateway call row inside the assignment write transaction."""
    call_id = make_id("gwc")
    conn.execute(
        """INSERT INTO gateway_calls (id, key_id, key_name, caller, agent_id, run_id, session_id, thread_key, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (call_id, key_id, key_name, caller, agent_id, run_id, session_id, thread_key, now_iso()),
    )
    return call_id


_SPEND_SQL = """SELECT gc.key_id AS key_id, COALESCE(SUM(r.cost_usd), 0) AS spend
                FROM gateway_calls gc JOIN runs r ON r.session_id = gc.session_id
                {where} GROUP BY gc.key_id"""


class GatewayKeyService:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _payload(row: sqlite3.Row, spend_usd: float = 0.0) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "key_prefix": row["key_prefix"],
            "allowed_agents": jload(row["allowed_agents"], []),
            "max_budget_usd": row["max_budget_usd"],
            "max_spend_usd": row["max_spend_usd"],
            "max_wait_s": row["max_wait_s"],
            "rate_limit_rpm": row["rate_limit_rpm"],
            "calls_total": int(row["calls_total"] or 0),
            "spend_usd": round(float(spend_usd or 0.0), 6),
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_used_at": row["last_used_at"],
        }

    @staticmethod
    def _spend_for_key(conn: sqlite3.Connection, key_id: str) -> float:
        row = conn.execute(
            """SELECT COALESCE(SUM(r.cost_usd), 0) AS spend FROM gateway_calls gc
               JOIN runs r ON r.session_id = gc.session_id WHERE gc.key_id = ?""",
            (key_id,),
        ).fetchone()
        return float(row["spend"] or 0.0)

    def spend_for_key(self, key_id: str) -> float:
        return self._spend_for_key(self.db.read(), key_id)

    def list_keys(self) -> list[dict[str, Any]]:
        conn = self.db.read()
        rows = conn.execute("SELECT * FROM gateway_keys ORDER BY created_at DESC").fetchall()
        spend = {
            row["key_id"]: float(row["spend"] or 0.0)
            for row in conn.execute(_SPEND_SQL.format(where="WHERE gc.key_id IS NOT NULL")).fetchall()
        }
        return [self._payload(row, spend.get(row["id"], 0.0)) for row in rows]

    def get_key(self, key_id: str) -> dict[str, Any]:
        conn = self.db.read()
        row = conn.execute("SELECT * FROM gateway_keys WHERE id = ?", (key_id,)).fetchone()
        if row is None:
            raise NotFound(f"gateway key {key_id!r} not found")
        return self._payload(row, self._spend_for_key(conn, key_id))

    def list_calls(self, key: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Recent gateway model calls (owner-token calls included; key_id is null for them)."""
        conn = self.db.read()
        where = ""
        params: list[Any] = []
        if key:
            where = "WHERE gc.key_name = ? OR gc.key_id = ?"
            params.extend([key, key])
        sql = f"""SELECT gc.id, gc.key_id, gc.key_name, gc.caller, gc.agent_id, a.name AS agent_name, gc.run_id, gc.session_id,
                         gc.thread_key, gc.created_at, r.status AS run_status, r.termination_reason,
                         COALESCE((SELECT SUM(r2.cost_usd) FROM runs r2 WHERE r2.session_id = gc.session_id), 0) AS cost_usd
                  FROM gateway_calls gc
                  LEFT JOIN runs r ON r.id = gc.run_id
                  LEFT JOIN agents a ON a.id = gc.agent_id
                  {where}
                  ORDER BY gc.created_at DESC, gc.rowid DESC LIMIT ?"""
        rows = conn.execute(sql, (*params, max(1, min(int(limit), 200)))).fetchall()
        return [
            {
                "id": row["id"],
                "key_id": row["key_id"],
                "key_name": row["key_name"] or None,
                "caller": row["caller"],
                "agent": row["agent_name"] or "",
                "agent_id": row["agent_id"],
                "run_id": row["run_id"],
                "session_id": row["session_id"],
                "thread_key": row["thread_key"],
                "run_status": row["run_status"],
                "termination_reason": row["termination_reason"],
                "cost_usd": round(float(row["cost_usd"] or 0.0), 6),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def create_key(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise BadRequest("payload must be an object")
        name = _clean_name(data.get("name"))
        max_budget = _clean_limit(data.get("max_budget_usd"), "max_budget_usd")
        max_spend = _clean_limit(data.get("max_spend_usd"), "max_spend_usd")
        max_wait = _clean_limit(data.get("max_wait_s"), "max_wait_s", maximum=MAX_WAIT_CAP_S)
        rate_limit = _clean_rpm(data.get("rate_limit_rpm"))
        secret = KEY_PREFIX + secrets.token_urlsafe(24)
        with self.db.write() as conn:
            if conn.execute("SELECT 1 FROM gateway_keys WHERE name = ?", (name,)).fetchone():
                raise Conflict(f"gateway key name {name!r} is already taken")
            allowed = _clean_allowed_agents(conn, data.get("allowed_agents"))
            key_id = make_id("gky")
            now = now_iso()
            conn.execute(
                """INSERT INTO gateway_keys (id, name, key_hash, key_prefix, allowed_agents, max_budget_usd, max_spend_usd, max_wait_s, rate_limit_rpm, enabled, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (key_id, name, hash_key(secret), secret[:12], jdump(allowed), max_budget, max_spend, max_wait, rate_limit, now, now),
            )
            append_audit(
                conn, "owner", "gateway_key.created", "gateway_key", key_id,
                {
                    "name": name,
                    "key_prefix": secret[:12],
                    "allowed_agents": allowed,
                    "max_budget_usd": max_budget,
                    "max_spend_usd": max_spend,
                    "max_wait_s": max_wait,
                    "rate_limit_rpm": rate_limit,
                },
            )
            return {**self._payload(conn.execute("SELECT * FROM gateway_keys WHERE id = ?", (key_id,)).fetchone(), 0.0), "key": secret}

    def update_key(self, key_id: str, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise BadRequest("payload must be an object")
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM gateway_keys WHERE id = ?", (key_id,)).fetchone()
            if row is None:
                raise NotFound(f"gateway key {key_id!r} not found")
            changes: dict[str, Any] = {}
            allowed = jload(row["allowed_agents"], [])
            if "allowed_agents" in data:
                allowed = _clean_allowed_agents(conn, data["allowed_agents"])
                changes["allowed_agents"] = allowed
            max_budget = row["max_budget_usd"]
            if "max_budget_usd" in data:
                max_budget = _clean_limit(data["max_budget_usd"], "max_budget_usd")
                changes["max_budget_usd"] = max_budget
            max_spend = row["max_spend_usd"]
            if "max_spend_usd" in data:
                max_spend = _clean_limit(data["max_spend_usd"], "max_spend_usd")
                changes["max_spend_usd"] = max_spend
            max_wait = row["max_wait_s"]
            if "max_wait_s" in data:
                max_wait = _clean_limit(data["max_wait_s"], "max_wait_s", maximum=MAX_WAIT_CAP_S)
                changes["max_wait_s"] = max_wait
            rate_limit = row["rate_limit_rpm"]
            if "rate_limit_rpm" in data:
                rate_limit = _clean_rpm(data["rate_limit_rpm"])
                changes["rate_limit_rpm"] = rate_limit
            enabled = bool(row["enabled"])
            if "enabled" in data:
                if not isinstance(data["enabled"], bool):
                    raise BadRequest("enabled must be a boolean")
                enabled = data["enabled"]
                changes["enabled"] = enabled
            if not changes:
                raise BadRequest("nothing to update (allowed_agents, max_budget_usd, max_spend_usd, max_wait_s, rate_limit_rpm, enabled)")
            conn.execute(
                "UPDATE gateway_keys SET allowed_agents = ?, max_budget_usd = ?, max_spend_usd = ?, max_wait_s = ?, rate_limit_rpm = ?, enabled = ?, updated_at = ? WHERE id = ?",
                (jdump(allowed), max_budget, max_spend, max_wait, rate_limit, int(enabled), now_iso(), key_id),
            )
            append_audit(conn, "owner", "gateway_key.updated", "gateway_key", key_id, {"name": row["name"], "changes": changes})
            fresh = conn.execute("SELECT * FROM gateway_keys WHERE id = ?", (key_id,)).fetchone()
            return self._payload(fresh, self._spend_for_key(conn, key_id))

    def delete_key(self, key_id: str) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM gateway_keys WHERE id = ?", (key_id,)).fetchone()
            if row is None:
                raise NotFound(f"gateway key {key_id!r} not found")
            conn.execute("DELETE FROM gateway_keys WHERE id = ?", (key_id,))
            append_audit(conn, "owner", "gateway_key.deleted", "gateway_key", key_id, {"name": row["name"], "key_prefix": row["key_prefix"]})
            return {"removed": key_id, "name": row["name"]}

    def authenticate(self, secret: str | None) -> dict[str, Any] | None:
        """Resolve an enabled gateway key from its secret (constant hash lookup)."""
        if not secret or not secret.startswith(KEY_PREFIX):
            return None
        row = self.db.fetchone("SELECT * FROM gateway_keys WHERE key_hash = ?", (hash_key(secret),))
        if row is None or not int(row["enabled"]):
            return None
        try:
            with self.db.write() as conn:
                conn.execute("UPDATE gateway_keys SET last_used_at = ? WHERE id = ?", (now_iso(), row["id"]))
        except Exception:  # pragma: no cover - usage timestamp must not break authentication
            pass
        return {
            "id": row["id"],
            "name": row["name"],
            "allowed_agents": jload(row["allowed_agents"], []),
            "max_budget_usd": row["max_budget_usd"],
            "max_spend_usd": row["max_spend_usd"],
            "max_wait_s": row["max_wait_s"],
            "rate_limit_rpm": row["rate_limit_rpm"],
        }
