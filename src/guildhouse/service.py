from __future__ import annotations

import math
import sqlite3
from typing import Any

from pydantic import ValidationError

from .audit import append_audit, export_audit_ndjson, list_audit, verify_chain
from .config import Config
from .db import Database
from .events import append_event, count_session_events, tail_session_events
from .ledger import settle_prepared_as_unknown
from .policy import CharterSpec
from .prompts import build_root_user_message
from .providers import ProviderRouter
from .untrusted import scan_text
from .util import jdump, jload, make_id, now_iso, truncate, valid_agent_name


class ServiceError(Exception):
    pass


class NotFound(ServiceError):
    pass


class Conflict(ServiceError):
    pass


class BadRequest(ServiceError):
    pass


TERMINAL_STATUSES = ("completed", "partial", "failed", "cancelled")


def _charter_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "version": row["version"],
        "identity": row["identity"],
        "domain": row["domain"],
        "scope": row["scope"],
        "instructions": row["instructions"],
        "model": row["model"],
        "tools": jload(row["tools"], []),
        "delegates": jload(row["delegates"], {}),
        "messaging": jload(row["messaging"], {}),
        "budget": jload(row["budget"], {}),
        "created_at": row["created_at"],
    }


def _run_dict(row: sqlite3.Row, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    d = {
        "id": row["id"],
        "session_id": row["session_id"],
        "agent_id": row["agent_id"],
        "charter_id": row["charter_id"],
        "parent_run_id": row["parent_run_id"],
        "parent_tool_call_id": row["parent_tool_call_id"],
        "depth": row["depth"],
        "kind": row["kind"],
        "status": row["status"],
        "termination_reason": row["termination_reason"],
        "goal": row["goal"],
        "brief": jload(row["brief"], {}),
        "scope_paths": jload(row["scope_paths"], ["."]),
        "tools": jload(row["tools"], []),
        "attempt": row["attempt"],
        "summary": row["summary"],
        "error": row["error"],
        "flags": jload(row["flags"], []),
        "cost_usd": round(float(row["cost_usd"]), 6),
        "reserved_usd": round(float(row["reserved_usd"]), 6),
        "turns": row["turns"],
        "active_ms": row["active_ms"],
        "message_id": row["message_id"],
        "reply_message_id": row["reply_message_id"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "updated_at": row["updated_at"],
    }
    if extra:
        d.update(extra)
    return d


def _message_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "sender_kind": row["sender_kind"],
        "sender_agent_id": row["sender_agent_id"],
        "reply_to": row["reply_to"],
        "subject": row["subject"],
        "body": row["body"],
        "status": row["status"],
        "run_id": row["run_id"],
        "created_at": row["created_at"],
        "delivered_at": row["delivered_at"],
        "answered_at": row["answered_at"],
        "metadata": jload(row["metadata"], {}) if "metadata" in row.keys() else {},
    }


def _approval_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["request"] = jload(d.get("request"), {})
    return d


def _fmt_pydantic(exc: ValidationError) -> str:
    first = exc.errors()[0]
    loc = ".".join(str(p) for p in first.get("loc", []))
    msg = first.get("msg", "invalid value")
    return f"{loc}: {msg}" if loc else msg


def fts_add(conn: sqlite3.Connection, kind: str, ref_id: str, agent_id: str | None, session_id: str | None, title: str, body: str) -> None:
    conn.execute(
        "INSERT INTO search_fts (kind, ref_id, agent_id, session_id, title, body) VALUES (?, ?, ?, ?, ?, ?)",
        (kind, ref_id, agent_id or "", session_id or "", title or "", body or ""),
    )


def evidence_add(conn: sqlite3.Connection, run_id: str, session_id: str, ev: dict[str, Any]) -> None:
    """Insert engine-collected evidence, deduplicated and capped per run."""
    from .tools import evidence_fingerprint

    fp = evidence_fingerprint(ev)
    existing = conn.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN excerpt_sha256 = ? AND path = ? AND line_start IS ? AND line_end IS ? THEN 1 ELSE 0 END) AS dup FROM evidence WHERE run_id = ?",
        (fp, ev["path"], ev.get("line_start"), ev.get("line_end"), run_id),
    ).fetchone()
    if existing["n"] >= 60 or (existing["dup"] or 0) > 0:
        return
    conn.execute(
        """INSERT INTO evidence (run_id, session_id, path, line_start, line_end, excerpt, excerpt_sha256, source_tool, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id,
            session_id,
            ev["path"],
            ev.get("line_start"),
            ev.get("line_end"),
            (ev.get("excerpt") or "")[:1400],
            fp,
            ev.get("source_tool", "unknown"),
            now_iso(),
        ),
    )


class Service:
    def __init__(self, db: Database, config: Config, router: ProviderRouter):
        self.db = db
        self.config = config
        self.router = router

    # ------------------------------------------------------------------ agents
    def _agent_row(self, conn: sqlite3.Connection, ref: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM agents WHERE id = ? OR name = ?", (ref, ref)).fetchone()
        if row is None:
            raise NotFound(f"agent {ref!r} not found")
        return row

    def _latest_charter(self, conn: sqlite3.Connection, agent_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM charters WHERE agent_id = ? ORDER BY version DESC LIMIT 1", (agent_id,)
        ).fetchone()
        if row is None:
            raise NotFound(f"agent {agent_id} has no charter")
        return row

    def _validate_charter(self, agent_name: str, raw: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise BadRequest("charter must be an object")
        merged = dict(raw)
        try:
            spec = CharterSpec.model_validate(merged)
        except ValidationError as exc:
            raise BadRequest(f"invalid charter: {_fmt_pydantic(exc)}") from exc
        data = spec.model_dump()
        if agent_name in data["delegates"]["roles"]:
            raise BadRequest("an agent cannot delegate to itself")
        if agent_name in data["messaging"]["allow"]:
            raise BadRequest("an agent cannot message itself")
        err = self.router.validate_model(data["model"])
        if err:
            raise BadRequest(err)
        return data

    def _agent_stats(self, conn: sqlite3.Connection, agent_id: str) -> dict[str, Any]:
        runs = conn.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status IN ('queued','running','waiting_approval','waiting_children') THEN 1 ELSE 0 END) AS active,
                      COALESCE(SUM(cost_usd), 0) AS spend
               FROM runs WHERE agent_id = ?""",
            (agent_id,),
        ).fetchone()
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM approvals WHERE status = 'pending' AND run_id IN (SELECT id FROM runs WHERE agent_id = ?)",
            (agent_id,),
        ).fetchone()
        return {
            "runs_total": int(runs["total"] or 0),
            "runs_active": int(runs["active"] or 0),
            "spend_usd": round(float(runs["spend"] or 0), 6),
            "pending_approvals": int(pending["n"] or 0),
        }

    def _agent_payload(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        charter = _charter_dict(self._latest_charter(conn, row["id"]))
        return {
            "id": row["id"],
            "name": row["name"],
            "title": row["title"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "charter": charter,
            "version": charter["version"],
            "stats": self._agent_stats(conn, row["id"]),
        }

    def list_agents(self) -> list[dict[str, Any]]:
        conn = self.db.read()
        rows = conn.execute("SELECT * FROM agents ORDER BY created_at ASC").fetchall()
        return [self._agent_payload(conn, r) for r in rows]

    def get_agent(self, ref: str) -> dict[str, Any]:
        conn = self.db.read()
        row = self._agent_row(conn, ref)
        payload = self._agent_payload(conn, row)
        charters = conn.execute(
            "SELECT * FROM charters WHERE agent_id = ? ORDER BY version DESC", (row["id"],)
        ).fetchall()
        payload["charters"] = [_charter_dict(c) for c in charters]
        runs = conn.execute(
            """SELECT r.*, a.name AS agent_name, a.title AS agent_title, s.title AS session_title
               FROM runs r JOIN agents a ON a.id = r.agent_id JOIN sessions s ON s.id = r.session_id
               WHERE r.agent_id = ? ORDER BY r.created_at DESC LIMIT 12""",
            (row["id"],),
        ).fetchall()
        payload["recent_runs"] = [_run_dict(r, {"agent_name": r["agent_name"], "agent_title": r["agent_title"], "session_title": r["session_title"]}) for r in runs]
        messages = conn.execute(
            "SELECT * FROM messages WHERE agent_id = ? ORDER BY created_at DESC LIMIT 30", (row["id"],)
        ).fetchall()
        payload["recent_messages"] = [_message_dict(m) for m in messages]
        return payload

    def create_agent(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name", "")).strip().lower()
        if not valid_agent_name(name):
            raise BadRequest("agent name must match ^[a-z][a-z0-9-]{1,39}$ (lowercase letters, digits, dashes)")
        raw_charter = data.get("charter") or {}
        if not isinstance(raw_charter, dict):
            raise BadRequest("charter must be an object")
        charter = self._validate_charter(name, raw_charter)
        title = str(data.get("title") or charter["identity"][:60]).strip()[:120] or name
        agent_id = make_id("agt")
        now = now_iso()
        with self.db.write() as conn:
            if conn.execute("SELECT 1 FROM agents WHERE name = ?", (name,)).fetchone():
                raise Conflict(f"agent name {name!r} is already taken")
            conn.execute("INSERT INTO agents (id, name, title, status, created_at, updated_at) VALUES (?, ?, ?, 'active', ?, ?)", (agent_id, name, title, now, now))
            conn.execute(
                """INSERT INTO charters (id, agent_id, version, identity, domain, scope, instructions, model, tools, delegates, messaging, budget, created_at)
                   VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    make_id("chr"),
                    agent_id,
                    charter["identity"],
                    charter["domain"],
                    charter["scope"],
                    charter["instructions"],
                    charter["model"],
                    jdump(charter["tools"]),
                    jdump(charter["delegates"]),
                    jdump(charter["messaging"]),
                    jdump(charter["budget"]),
                    now,
                ),
            )
            append_audit(conn, "owner", "agent.created", "agent", agent_id, {"name": name, "title": title, "model": charter["model"]})
            append_audit(conn, "owner", "charter.created", "agent", agent_id, {"version": 1, "model": charter["model"], "tools": charter["tools"]})
        return self.get_agent(agent_id)

    def update_agent(self, ref: str, data: dict[str, Any]) -> dict[str, Any]:
        with self.db.write() as conn:
            row = self._agent_row(conn, ref)
            title = data.get("title")
            status = data.get("status")
            if title is not None:
                title = str(title).strip()[:120]
                if not title:
                    raise BadRequest("title must not be empty")
            if status is not None and status not in ("active", "paused"):
                raise BadRequest("status must be 'active' or 'paused'")
            now = now_iso()
            if title is not None:
                conn.execute("UPDATE agents SET title = ?, updated_at = ? WHERE id = ?", (title, now, row["id"]))
            if status is not None:
                conn.execute("UPDATE agents SET status = ?, updated_at = ? WHERE id = ?", (status, now, row["id"]))
            append_audit(conn, "owner", "agent.updated", "agent", row["id"], {"title": title, "status": status})
        return self.get_agent(row["id"])

    def create_charter(self, ref: str, raw: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise BadRequest("charter must be an object")
        with self.db.write() as conn:
            row = self._agent_row(conn, ref)
            charter = self._validate_charter(row["name"], raw)
            version = conn.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM charters WHERE agent_id = ?", (row["id"],)
            ).fetchone()["v"]
            conn.execute(
                """INSERT INTO charters (id, agent_id, version, identity, domain, scope, instructions, model, tools, delegates, messaging, budget, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    make_id("chr"),
                    row["id"],
                    version,
                    charter["identity"],
                    charter["domain"],
                    charter["scope"],
                    charter["instructions"],
                    charter["model"],
                    jdump(charter["tools"]),
                    jdump(charter["delegates"]),
                    jdump(charter["messaging"]),
                    jdump(charter["budget"]),
                    now_iso(),
                ),
            )
            append_audit(conn, "owner", "charter.created", "agent", row["id"], {"version": version, "model": charter["model"], "tools": charter["tools"]})
        return self.get_agent(row["id"])

    # ---------------------------------------------------------------- messages
    def _insert_message(
        self,
        conn: sqlite3.Connection,
        *,
        agent_id: str,
        sender_kind: str,
        sender_agent_id: str | None,
        subject: str,
        body: str,
        reply_to: str | None = None,
        status: str = "queued",
        source_run_id: str | None = None,
        chain_id: str | None = None,
        chain_hop: int = 0,
        origin: str = "owner",
        origin_ref: str | None = None,
    ) -> str:
        msg_id = make_id("msg")
        now = now_iso()
        conn.execute(
            """INSERT INTO messages (id, agent_id, sender_kind, sender_agent_id, reply_to, subject, body, status, created_at,
                                     source_run_id, chain_id, chain_hop, origin, origin_ref)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (msg_id, agent_id, sender_kind, sender_agent_id, reply_to, subject, body, status, now, source_run_id, chain_id, int(chain_hop), origin, origin_ref),
        )
        fts_add(conn, "message", msg_id, agent_id, None, subject or "Message", body)
        return msg_id

    def _create_root_run_for_message(self, conn: sqlite3.Connection, msg: sqlite3.Row, cap_usd: float | None = None, actor: str = "owner") -> dict[str, str]:
        agent = conn.execute("SELECT * FROM agents WHERE id = ?", (msg["agent_id"],)).fetchone()
        if agent is None:
            raise NotFound("message recipient agent no longer exists")
        if agent["status"] != "active":
            raise Conflict(f"agent {agent['name']} is paused")
        charter_row = self._latest_charter(conn, agent["id"])
        charter = _charter_dict(charter_row)
        err = self.router.validate_model(charter["model"])
        if err:
            raise BadRequest(err)
        cap = float(charter["budget"].get("max_cost_usd", 2.0))
        if cap_usd is not None:
            cap_usd = float(cap_usd)
            if not math.isfinite(cap_usd) or cap_usd <= 0:
                raise BadRequest("budget_usd must be a finite positive number")
            if cap_usd > cap + 1e-9:
                raise BadRequest(f"budget_usd {cap_usd} exceeds the charter cap {cap}")
            cap = cap_usd
        keys = msg.keys()
        hop = int(msg["chain_hop"] or 0) if "chain_hop" in keys else 0
        incoming_chain = msg["chain_id"] if "chain_id" in keys else None
        if "budget_cap_usd" in keys and msg["budget_cap_usd"] is not None:
            try:
                msg_cap = float(msg["budget_cap_usd"])
            except (TypeError, ValueError):
                msg_cap = None
            if msg_cap is not None and math.isfinite(msg_cap) and msg_cap > 0:
                cap = min(cap, msg_cap)
        if msg["sender_kind"] == "agent" and hop > 0:
            # Message-triggered sessions never get the full charter cap; the recipient's
            # messaging policy bounds inbound spend and chain limits bound the chain length.
            inbound_cap = float((charter.get("messaging") or {}).get("inbound_budget_usd", 0.25))
            cap = min(cap, inbound_cap)
        now = now_iso()
        session_id = make_id("ses")
        run_id = make_id("run")
        chain_id = incoming_chain or session_id
        max_depth = 0
        if "delegate" in charter["tools"] and charter["delegates"].get("roles"):
            max_depth = min(int(charter["delegates"].get("max_depth", 1)), 2)
        conn.execute(
            """INSERT INTO sessions (id, title, root_agent_id, budget_cap_usd, max_depth, status, next_seq, chain_id, chain_hop, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'active', 1, ?, ?, ?, ?)""",
            (session_id, truncate(msg["body"], 80), agent["id"], cap, max_depth, chain_id, hop, now, now),
        )
        conn.execute(
            "INSERT INTO budget_trees (session_id, cap_usd, spent_usd, reserved_usd, stop_flag, warn_sent, updated_at) VALUES (?, ?, 0, 0, 0, 0, ?)",
            (session_id, cap, now),
        )
        checkpoint = jdump(
            {
                "messages": [{"role": "user", "content": build_root_user_message(msg["body"])}],
                "pending": [],
                "turns": 0,
                "pending_call_id": None,
            }
        )
        conn.execute(
            """INSERT INTO runs (id, session_id, agent_id, charter_id, depth, kind, status, goal, brief, scope_paths, tools, checkpoint, message_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, 0, 'root', 'queued', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                session_id,
                agent["id"],
                charter_row["id"],
                msg["body"],
                jdump({"goal": msg["body"]}),
                jdump(["."]),
                jdump(charter["tools"]),
                checkpoint,
                msg["id"],
                now,
                now,
            ),
        )
        conn.execute("UPDATE sessions SET root_run_id = ?, updated_at = ? WHERE id = ?", (run_id, now, session_id))
        conn.execute(
            "UPDATE messages SET status = 'running', run_id = ?, delivered_at = ?, answered_at = NULL WHERE id = ?",
            (run_id, now, msg["id"]),
        )
        conn.execute("UPDATE search_fts SET session_id = ? WHERE kind = 'message' AND ref_id = ?", (session_id, msg["id"]))
        append_event(conn, session_id, "run.created", {"run_id": run_id, "agent": agent["name"], "agent_title": agent["title"], "kind": "root", "goal_preview": truncate(msg["body"], 160)}, run_id=run_id)
        append_audit(conn, actor, "run.created", "run", run_id, {"session_id": session_id, "agent": agent["name"], "kind": "root", "cap_usd": cap}, session_id=session_id)
        # External channel content is untrusted: surface instruction-injection flags on the run
        # itself so the timeline/outcome show them before the agent reads anything. The stored
        # message body already carries the untrusted envelope, so scan the raw inbound text from
        # the inbox row instead (otherwise every envelope is a false role_tag_injection flag).
        if "origin" in msg.keys() and msg["origin"] == "channel":
            raw_body = msg["body"]
            if msg["origin_ref"]:
                inbox = conn.execute("SELECT body FROM inbox_messages WHERE id = ?", (msg["origin_ref"],)).fetchone()
                if inbox is not None:
                    raw_body = inbox["body"]
            channel_flags = scan_text(raw_body)
            if channel_flags:
                conn.execute("UPDATE runs SET flags = ? WHERE id = ?", (jdump(channel_flags[:20]), run_id))
                append_event(conn, session_id, "run.flag", {"run_id": run_id, "source": "channel", "flags": channel_flags[:20]}, run_id=run_id)
        return {"session_id": session_id, "run_id": run_id, "message_id": msg["id"]}

    def assign(
        self,
        agent_ref: str,
        goal: str,
        budget_usd: float | None = None,
        subject: str = "Assignment",
        origin: str = "owner",
        origin_ref: str | None = None,
        actor: str = "owner",
    ) -> dict[str, Any]:
        goal = (goal or "").strip()
        if len(goal) < 8:
            raise BadRequest("goal must contain at least 8 characters")
        if len(goal) > 8000:
            raise BadRequest("goal must be at most 8000 characters")
        with self.db.write() as conn:
            agent = self._agent_row(conn, agent_ref)
            if agent["status"] != "active":
                raise Conflict(f"agent {agent['name']} is paused")
            # Validate before creating the message so bad requests leave no residue.
            charter_row = self._latest_charter(conn, agent["id"])
            charter = _charter_dict(charter_row)
            err = self.router.validate_model(charter["model"])
            if err:
                raise BadRequest(err)
            cap = float(charter["budget"].get("max_cost_usd", 2.0))
            if budget_usd is not None:
                try:
                    budget_usd = float(budget_usd)
                except (TypeError, ValueError) as exc:
                    raise BadRequest("budget_usd must be a number") from exc
                if not math.isfinite(budget_usd) or budget_usd <= 0 or budget_usd > cap + 1e-9:
                    raise BadRequest(f"budget_usd must be a finite number between 0 and the charter cap {cap}")
            msg_id = self._insert_message(
                conn,
                agent_id=agent["id"],
                sender_kind="human",
                sender_agent_id=None,
                subject=subject[:200],
                body=goal,
                origin=origin,
                origin_ref=origin_ref,
            )
            audit_data: dict[str, Any] = {"to": agent["name"], "subject": subject[:200]}
            if origin != "owner":
                audit_data.update({"origin": origin, "origin_ref": origin_ref})
            append_audit(conn, actor, "message.created", "message", msg_id, audit_data, session_id=None)
            msg = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
            out = self._create_root_run_for_message(conn, msg, cap_usd=budget_usd, actor=actor)
            return out

    def send_message_to_agent(
        self,
        to_name: str,
        body: str,
        *,
        sender_kind: str = "human",
        sender_agent_id: str | None = None,
        subject: str = "",
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        body = (body or "").strip()
        if len(body) < 1:
            raise BadRequest("message body must not be empty")
        if len(body) > 8000:
            raise BadRequest("message body must be at most 8000 characters")
        with self.db.write() as conn:
            agent = self._agent_row(conn, to_name)
            msg_id = self._insert_message(
                conn, agent_id=agent["id"], sender_kind=sender_kind, sender_agent_id=sender_agent_id, subject=subject[:200], body=body, reply_to=reply_to, status="queued"
            )
            append_audit(conn, "owner" if sender_kind == "human" else f"agent:{sender_agent_id}", "message.created", "message", msg_id, {"to": agent["name"], "subject": subject[:200]})
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
            return _message_dict(row)

    def dispatch_queued_message(self, conn: sqlite3.Connection, msg: sqlite3.Row) -> dict[str, str] | None:
        """Called by the runtime dispatcher inside a write transaction."""
        try:
            return self._create_root_run_for_message(conn, msg)
        except Conflict:
            return None
        except (BadRequest, NotFound) as exc:
            now = now_iso()
            conn.execute("UPDATE messages SET status = 'failed', answered_at = ? WHERE id = ?", (now, msg["id"]))
            self._insert_message(
                conn,
                agent_id=msg["agent_id"],
                sender_kind="system",
                sender_agent_id=None,
                subject="Delivery failed",
                body=f"Your message could not be delivered: {exc}",
                reply_to=msg["id"],
                status="answered",
            )
            append_audit(conn, "system", "message.failed", "message", msg["id"], {"error": str(exc)})
            return None

    # --------------------------------------------------------------- approvals
    def decide_approval(self, approval_id: str, decision: str, reason: str = "", decided_by: str = "owner") -> dict[str, Any]:
        decision = {"approve": "approved", "approved": "approved", "deny": "denied", "denied": "denied"}.get((decision or "").lower())
        if decision is None:
            raise BadRequest("decision must be 'approve' or 'deny'")
        reason = (reason or "").strip()[:500]
        with self.db.write() as conn:
            approval = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if approval is None:
                raise NotFound(f"approval {approval_id!r} not found")
            if approval["status"] != "pending":
                raise Conflict(f"approval is already {approval['status']}")
            run = conn.execute("SELECT * FROM runs WHERE id = ?", (approval["run_id"],)).fetchone()
            if run is None:
                raise NotFound("approval run no longer exists")
            if run["status"] != "waiting_approval":
                raise Conflict(f"run {run['id']} is {run['status']}, not waiting_approval")
            now = now_iso()
            conn.execute(
                "UPDATE approvals SET status = ?, decision_reason = ?, decided_by = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                (decision, reason, decided_by, now, approval_id),
            )
            conn.execute("UPDATE runs SET status = 'queued', updated_at = ? WHERE id = ? AND status = 'waiting_approval'", (now, run["id"]))
            req = jload(approval["request"], {})
            append_event(
                conn,
                approval["session_id"],
                "approval.decided",
                {"approval_id": approval_id, "decision": decision, "reason": reason, "decided_by": decided_by, "tool": approval["tool_name"], "summary": req.get("summary", "")},
                run_id=run["id"],
            )
            append_audit(conn, decided_by, "approval.decided", "approval", approval_id, {"decision": decision, "reason": reason, "run_id": run["id"], "tool": approval["tool_name"]}, session_id=approval["session_id"])
            updated = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            return {"approval": _approval_dict(updated), "run_id": run["id"]}

    def list_approvals(self, status: str = "pending", limit: int = 100) -> list[dict[str, Any]]:
        conn = self.db.read()
        sql = """SELECT ap.*, r.agent_id AS agent_id, r.status AS run_status, r.goal AS run_goal,
                        r.parent_run_id AS parent_run_id, r.depth AS depth, a.name AS agent_name, a.title AS agent_title,
                        s.title AS session_title
                 FROM approvals ap
                 JOIN runs r ON r.id = ap.run_id
                 JOIN agents a ON a.id = r.agent_id
                 JOIN sessions s ON s.id = ap.session_id"""
        params: tuple = ()
        if status and status != "all":
            sql += " WHERE ap.status = ?"
            params = (status,)
        sql += " ORDER BY ap.created_at DESC, ap.rowid DESC LIMIT ?"
        params = (*params, max(1, min(int(limit), 300)))
        rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = _approval_dict(r)
            out.append(d)
        return out

    # -------------------------------------------------------------------- runs
    @staticmethod
    def _agent_id_for_filter(conn: sqlite3.Connection, ref: str | None) -> str | None:
        """Accept an agent id or name in filters; unknown refs stay as-is (no matches)."""
        if not ref:
            return None
        row = conn.execute("SELECT id FROM agents WHERE id = ? OR name = ?", (ref, ref)).fetchone()
        return row["id"] if row is not None else ref

    def list_runs(self, limit: int = 50, agent_id: str | None = None, status: str | None = None, session_id: str | None = None) -> list[dict[str, Any]]:
        conn = self.db.read()
        agent_id = self._agent_id_for_filter(conn, agent_id)
        sql = """SELECT r.*, a.name AS agent_name, a.title AS agent_title, s.title AS session_title
                 FROM runs r JOIN agents a ON a.id = r.agent_id JOIN sessions s ON s.id = r.session_id WHERE 1=1"""
        params: list[Any] = []
        if agent_id:
            sql += " AND r.agent_id = ?"
            params.append(agent_id)
        if status:
            sql += " AND r.status = ?"
            params.append(status)
        if session_id:
            sql += " AND r.session_id = ?"
            params.append(session_id)
        sql += " ORDER BY r.created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [_run_dict(r, {"agent_name": r["agent_name"], "agent_title": r["agent_title"], "session_title": r["session_title"]}) for r in rows]

    def _session_payload(self, conn: sqlite3.Connection, session_id: str) -> dict[str, Any]:
        s = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if s is None:
            raise NotFound(f"session {session_id!r} not found")
        tree = conn.execute(
            """SELECT r.*, a.name AS agent_name, a.title AS agent_title, c.version AS charter_version
               FROM runs r JOIN agents a ON a.id = r.agent_id JOIN charters c ON c.id = r.charter_id
               WHERE r.session_id = ? ORDER BY r.depth ASC, r.created_at ASC""",
            (session_id,),
        ).fetchall()
        budget = conn.execute("SELECT * FROM budget_trees WHERE session_id = ?", (session_id,)).fetchone()
        root = conn.execute("SELECT * FROM agents WHERE id = ?", (s["root_agent_id"],)).fetchone()
        return {
            "id": s["id"],
            "title": s["title"],
            "root_agent_id": s["root_agent_id"],
            "root_agent_name": root["name"] if root else "",
            "root_run_id": s["root_run_id"],
            "budget_cap_usd": float(s["budget_cap_usd"]),
            "max_depth": s["max_depth"],
            "status": s["status"],
            "last_seq": int(s["next_seq"]) - 1,
            "created_at": s["created_at"],
            "updated_at": s["updated_at"],
            "budget": {
                "cap_usd": float(budget["cap_usd"]) if budget else float(s["budget_cap_usd"]),
                "spent_usd": round(float(budget["spent_usd"]), 6) if budget else 0.0,
                "reserved_usd": round(float(budget["reserved_usd"]), 6) if budget else 0.0,
                "stop_flag": bool(budget["stop_flag"]) if budget else False,
                "stop_reason": budget["stop_reason"] if budget else None,
            } if budget else None,
            "tree": [
                _run_dict(r, {"agent_name": r["agent_name"], "agent_title": r["agent_title"], "charter_version": r["charter_version"]})
                for r in tree
            ],
        }

    def get_session(self, session_id: str) -> dict[str, Any]:
        conn = self.db.read()
        payload = self._session_payload(conn, session_id)
        total = count_session_events(conn, session_id)
        payload["events"] = tail_session_events(conn, session_id, 2000)
        payload["events_truncated"] = total > len(payload["events"])
        payload["events_total"] = total
        return payload

    def get_run(self, run_id: str) -> dict[str, Any]:
        conn = self.db.read()
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise NotFound(f"run {run_id!r} not found")
        agent = conn.execute("SELECT * FROM agents WHERE id = ?", (row["agent_id"],)).fetchone()
        session = self._session_payload(conn, row["session_id"])
        total_events = count_session_events(conn, row["session_id"])
        events = tail_session_events(conn, row["session_id"], 2000)
        approvals = conn.execute(
            "SELECT * FROM approvals WHERE session_id = ? ORDER BY created_at ASC", (row["session_id"],)
        ).fetchall()
        artifacts = conn.execute(
            "SELECT id, session_id, run_id, agent_id, name, mime, sha256, size_bytes, created_at FROM artifacts WHERE session_id = ? ORDER BY created_at ASC",
            (row["session_id"],),
        ).fetchall()
        evidence = conn.execute(
            "SELECT * FROM evidence WHERE session_id = ? ORDER BY id ASC", (row["session_id"],)
        ).fetchall()
        usage = conn.execute(
            "SELECT * FROM usage_ledger WHERE session_id = ? ORDER BY id ASC", (row["session_id"],)
        ).fetchall()
        charter = conn.execute("SELECT * FROM charters WHERE id = ?", (row["charter_id"],)).fetchone()
        return {
            "run": _run_dict(row, {"agent_name": agent["name"] if agent else "", "agent_title": agent["title"] if agent else "", "charter_version": charter["version"] if charter else 0}),
            "session": {k: v for k, v in session.items() if k != "tree"},
            "tree": session["tree"],
            "events": events,
            "events_truncated": total_events > len(events),
            "events_total": total_events,
            "approvals": [_approval_dict(a) for a in approvals],
            "artifacts": [dict(a) for a in artifacts],
            "evidence": [dict(e) for e in evidence],
            "usage": [dict(u) for u in usage],
        }

    def cancel_run(self, run_id: str, reason: str = "owner cancelled", actor: str = "owner") -> dict[str, Any]:
        """Cancel a run and its active descendants. Monotonic and idempotent."""
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                raise NotFound(f"run {run_id!r} not found")
            subtree = conn.execute(
                """WITH RECURSIVE tree(id) AS (
                       SELECT ?
                       UNION ALL SELECT r.id FROM runs r JOIN tree t ON r.parent_run_id = t.id
                   ) SELECT id FROM tree""",
                (run_id,),
            ).fetchall()
            ids = [r["id"] for r in subtree]
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(f"SELECT * FROM runs WHERE id IN ({placeholders})", tuple(ids)).fetchall()
            now = now_iso()
            cancelled: list[str] = []
            for r in rows:
                if r["status"] in TERMINAL_STATUSES:
                    continue
                run_dict = dict(r)
                cp = jload(run_dict.get("checkpoint"), {}) or {}
                if cp.get("pending_call_id"):
                    settle_prepared_as_unknown(conn, run_dict, cp, reason="cancelled")
                conn.execute(
                    "UPDATE runs SET status = 'cancelled', termination_reason = 'cancelled', checkpoint = ?, ended_at = ?, updated_at = ? WHERE id = ? AND status NOT IN ('completed','partial','failed','cancelled')",
                    (jdump(cp), now, now, r["id"]),
                )
                cancelled.append(r["id"])
                append_event(conn, r["session_id"], "run.cancelled", {"run_id": r["id"], "reason": reason}, run_id=r["id"])
                append_audit(conn, actor, "run.cancelled", "run", r["id"], {"reason": reason, "cascade_from": run_id}, session_id=r["session_id"])
                if r["parent_run_id"] is None:
                    conn.execute("UPDATE sessions SET status = 'cancelled', updated_at = ? WHERE id = ?", (now, r["session_id"]))
                    if r["message_id"]:
                        conn.execute("UPDATE messages SET status = 'cancelled', answered_at = ? WHERE id = ?", (now, r["message_id"]))
            if cancelled:
                conn.execute(
                    f"UPDATE approvals SET status = 'cancelled', decided_by = 'system', decision_reason = 'run cancelled', decided_at = ? WHERE status = 'pending' AND run_id IN ({placeholders})",
                    (now, *ids),
                )
            return {"run_id": run_id, "cancelled_ids": cancelled}

    # --------------------------------------------------------------- artifacts
    def get_artifact(self, artifact_id: str) -> dict[str, Any]:
        conn = self.db.read()
        row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        if row is None:
            raise NotFound(f"artifact {artifact_id!r} not found")
        raw = bytes(row["content"])
        text = None
        if row["mime"].startswith("text/") or row["mime"] == "application/json":
            text = raw.decode("utf-8", errors="replace")
        return {
            "id": row["id"],
            "session_id": row["session_id"],
            "run_id": row["run_id"],
            "agent_id": row["agent_id"],
            "name": row["name"],
            "mime": row["mime"],
            "sha256": row["sha256"],
            "size_bytes": row["size_bytes"],
            "created_at": row["created_at"],
            "content": text,
        }

    def get_artifact_raw(self, artifact_id: str) -> tuple[bytes, dict[str, Any]]:
        conn = self.db.read()
        row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        if row is None:
            raise NotFound(f"artifact {artifact_id!r} not found")
        meta = {k: row[k] for k in ("id", "name", "mime", "sha256", "size_bytes")}
        return bytes(row["content"]), meta

    # ------------------------------------------------------------------ search
    @staticmethod
    def _like_pattern(q: str) -> str:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    def search(self, q: str, agent_id: str | None = None, kind: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        q = (q or "").strip()
        if not q:
            return []
        q = q[:160]
        limit = max(1, min(int(limit), 50))
        conn = self.db.read()
        agent_id = self._agent_id_for_filter(conn, agent_id)
        filters = []
        params: list[Any] = []
        rows: list[dict[str, Any]] = []
        if len(q) >= 3:
            phrase = '"' + q.replace('"', '""') + '"'
            filter_params: list[Any] = [phrase]
            if agent_id:
                filters.append("agent_id = ?")
                filter_params.append(agent_id)
            if kind:
                filters.append("kind = ?")
                filter_params.append(kind)
            sql = (
                "SELECT kind, ref_id, agent_id, session_id, title, "
                "snippet(search_fts, 5, '[', ']', '…', 120) AS snippet "
                "FROM search_fts WHERE search_fts MATCH ?"
            )
            if filters:
                sql += " AND " + " AND ".join(filters)
            sql += " ORDER BY rank LIMIT ?"
            filter_params.append(limit)
            try:
                rows = [dict(r) for r in conn.execute(sql, tuple(filter_params)).fetchall()]
            except sqlite3.OperationalError:
                rows = []
        else:
            like = self._like_pattern(q)
            sql = "SELECT kind, ref_id, agent_id, session_id, title, body FROM search_fts WHERE (body LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\')"
            params = [like, like]
            if agent_id:
                sql += " AND agent_id = ?"
                params.append(agent_id)
            if kind:
                sql += " AND kind = ?"
                params.append(kind)
            sql += " LIMIT ?"
            params.append(limit)
            for r in conn.execute(sql, tuple(params)).fetchall():
                body = r["body"] or ""
                idx = body.lower().find(q.lower())
                if idx < 0:
                    snippet = truncate(body, 160)
                else:
                    lo = max(0, idx - 60)
                    hi = min(len(body), idx + len(q) + 80)
                    snippet = ("…" if lo > 0 else "") + body[lo:idx] + "[" + body[idx : idx + len(q)] + "]" + body[idx + len(q) : hi] + ("…" if hi < len(body) else "")
                rows.append({"kind": r["kind"], "ref_id": r["ref_id"], "agent_id": r["agent_id"], "session_id": r["session_id"], "title": r["title"], "snippet": snippet})
        out = []
        for r in rows:
            agent = None
            if r.get("agent_id"):
                agent = conn.execute("SELECT name, title FROM agents WHERE id = ?", (r["agent_id"],)).fetchone()
            out.append(
                {
                    **r,
                    "agent_name": agent["name"] if agent else "",
                    "agent_title": agent["title"] if agent else "",
                    "session_id": r.get("session_id") or None,
                }
            )
        return out

    # ------------------------------------------------------------ usage & audit
    def usage_summary(self, group_by: str = "agent") -> dict[str, Any]:
        if group_by not in ("agent", "model", "day"):
            raise BadRequest("group_by must be agent, model or day")
        conn = self.db.read()
        totals = conn.execute(
            "SELECT COUNT(*) AS calls, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens, COALESCE(SUM(completion_tokens),0) AS completion_tokens, COALESCE(SUM(cache_read_tokens),0) AS cache_read_tokens, COALESCE(SUM(cost_usd),0) AS cost_usd FROM usage_ledger"
        ).fetchone()
        if group_by == "agent":
            sql = """SELECT a.name AS key, a.title AS label, COUNT(u.id) AS calls, COALESCE(SUM(u.prompt_tokens),0) AS prompt_tokens,
                            COALESCE(SUM(u.completion_tokens),0) AS completion_tokens, COALESCE(SUM(u.cache_read_tokens),0) AS cache_read_tokens,
                            COALESCE(SUM(u.cost_usd),0) AS cost_usd
                     FROM usage_ledger u JOIN agents a ON a.id = u.agent_id GROUP BY a.id ORDER BY cost_usd DESC"""
        elif group_by == "model":
            sql = """SELECT model AS key, provider AS label, COUNT(*) AS calls, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,
                            COALESCE(SUM(completion_tokens),0) AS completion_tokens, COALESCE(SUM(cache_read_tokens),0) AS cache_read_tokens,
                            COALESCE(SUM(cost_usd),0) AS cost_usd
                     FROM usage_ledger GROUP BY model ORDER BY cost_usd DESC"""
        else:
            sql = """SELECT substr(created_at, 1, 10) AS key, '' AS label, COUNT(*) AS calls, COALESCE(SUM(prompt_tokens),0) AS prompt_tokens,
                            COALESCE(SUM(completion_tokens),0) AS completion_tokens, COALESCE(SUM(cache_read_tokens),0) AS cache_read_tokens,
                            COALESCE(SUM(cost_usd),0) AS cost_usd
                     FROM usage_ledger GROUP BY substr(created_at, 1, 10) ORDER BY key ASC"""
        rows = [dict(r) for r in conn.execute(sql).fetchall()]
        for r in rows:
            r["cost_usd"] = round(float(r["cost_usd"] or 0), 6)
        return {
            "group_by": group_by,
            "totals": {
                "calls": int(totals["calls"] or 0),
                "prompt_tokens": int(totals["prompt_tokens"] or 0),
                "completion_tokens": int(totals["completion_tokens"] or 0),
                "cache_read_tokens": int(totals["cache_read_tokens"] or 0),
                "cost_usd": round(float(totals["cost_usd"] or 0), 6),
            },
            "rows": rows,
        }

    def audit_list(self, limit: int = 100) -> list[dict[str, Any]]:
        return list_audit(self.db.read(), limit=limit)

    def audit_verify(self) -> dict[str, Any]:
        return verify_chain(self.db.read())

    def audit_export(self) -> str:
        return export_audit_ndjson(self.db.read())

    # -------------------------------------------------------------------- org
    def org_graph(self) -> dict[str, Any]:
        conn = self.db.read()
        agents = conn.execute("SELECT * FROM agents ORDER BY created_at ASC").fetchall()
        by_name = {a["name"]: a for a in agents}
        nodes = []
        edges = []
        for a in agents:
            payload = self._agent_payload(conn, a)
            charter = payload["charter"]
            roles = charter["delegates"].get("roles") or []
            nodes.append(
                {
                    "id": a["id"],
                    "name": a["name"],
                    "title": a["title"],
                    "status": a["status"],
                    "model": charter["model"],
                    "version": payload["version"],
                    "delegates": roles,
                    "stats": payload["stats"],
                    "identity": charter["identity"],
                }
            )
            for role in roles:
                target = by_name.get(role)
                edges.append({"source": a["id"], "source_name": a["name"], "target": target["id"] if target else None, "target_name": role})
        return {"nodes": nodes, "edges": edges, "totals": self.stats()}

    def stats(self) -> dict[str, Any]:
        conn = self.db.read()
        agents = conn.execute("SELECT COUNT(*) AS n, SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active FROM agents").fetchone()
        runs = conn.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN status IN ('queued','running','waiting_approval','waiting_children') THEN 1 ELSE 0 END) AS active
               FROM runs"""
        ).fetchone()
        approvals = conn.execute("SELECT COUNT(*) AS n FROM approvals WHERE status = 'pending'").fetchone()
        spend = conn.execute("SELECT COALESCE(SUM(spent_usd), 0) AS spent FROM budget_trees").fetchone()
        sessions = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()
        today = now_iso()[:10]
        spend_today = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) AS spent FROM usage_ledger WHERE substr(created_at, 1, 10) = ?",
            (today,),
        ).fetchone()
        return {
            "agents": int(agents["n"] or 0),
            "agents_active": int(agents["active"] or 0),
            "runs_total": int(runs["total"] or 0),
            "runs_active": int(runs["active"] or 0),
            "pending_approvals": int(approvals["n"] or 0),
            "sessions": int(sessions["n"] or 0),
            "spend_usd": round(float(spend["spent"] or 0), 6),
            "spend_today_usd": round(float(spend_today["spent"] or 0), 6),
        }
