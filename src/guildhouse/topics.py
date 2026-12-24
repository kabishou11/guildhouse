"""Topics: thin, durable coordination records spanning turns, days and agents.

A Topic is *not* a run and executes nothing. It records who is responsible, which
agents participate in what capacity, the current versioned brief, what the topic
is waiting on, links to evidence, and a causal activity log. The responsible
agent (or the owner) updates the brief with optimistic version checks; only the
responsible agent may publish a result-ready version.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .audit import append_audit
from .db import Database
from .service import BadRequest, Conflict, NotFound, fts_add
from .util import jdump, jload, make_id, now_iso, truncate

TOPIC_STATUSES = ("active", "waiting", "resolved", "archived")
LINK_KINDS = ("artifact", "run", "url", "pr", "doc", "message", "other")

BRIEF_FIELDS: dict[str, tuple[str, str, int]] = {
    # api field -> (column, activity label, max length)
    "summary": ("brief_summary", "summary", 2000),
    "facts": ("brief_facts", "facts", 4000),
    "next": ("brief_next", "next", 2000),
    "limitations": ("brief_limitations", "limitations", 2000),
}


class TopicPolicyError(Exception):
    """An agent attempted a topic action its membership does not permit."""


def _text(value: Any, name: str, max_len: int, min_len: int = 0, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise BadRequest(f"{name} must be a string")
    text = value.strip()
    if required and len(text) < min_len:
        raise BadRequest(f"{name} must be at least {min_len} characters")
    if len(text) > max_len:
        raise BadRequest(f"{name} must be at most {max_len} characters")
    return text


class TopicService:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _agent(conn: sqlite3.Connection, ref: Any) -> sqlite3.Row:
        if not isinstance(ref, str) or not ref.strip():
            raise BadRequest("agent reference must be a non-empty name or id")
        row = conn.execute("SELECT * FROM agents WHERE id = ? OR name = ?", (ref.strip(), ref.strip())).fetchone()
        if row is None:
            raise NotFound(f"agent {ref!r} not found")
        return row

    @staticmethod
    def _topic(conn: sqlite3.Connection, topic_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if row is None:
            raise NotFound(f"topic {topic_id!r} not found")
        return row

    @staticmethod
    def _activity(conn: sqlite3.Connection, topic_id: str, actor: str, kind: str, payload: dict[str, Any] | None = None) -> None:
        row = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM topic_activity WHERE topic_id = ?", (topic_id,)).fetchone()
        conn.execute(
            "INSERT INTO topic_activity (topic_id, seq, actor, type, payload, ts) VALUES (?, ?, ?, ?, ?, ?)",
            (topic_id, row["n"], actor, kind, jdump(payload or {}), now_iso()),
        )

    @staticmethod
    def _fts_sync(conn: sqlite3.Connection, topic_id: str) -> None:
        row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
        if row is None:
            return
        conn.execute("DELETE FROM search_fts WHERE kind = 'topic' AND ref_id = ?", (topic_id,))
        parts = [row["purpose"], row["completion_boundary"], row["brief_summary"], row["brief_facts"], row["brief_next"], row["brief_limitations"]]
        if row["waiting_on"]:
            parts.append(row["waiting_on"])
        if row["result_ready_version"] is not None:
            parts.append(f"result ready at brief v{row['result_ready_version']}")
        fts_add(conn, "topic", topic_id, row["responsible_agent_id"], "", row["title"], "\n".join(p for p in parts if p)[:65536])

    def _detail(self, conn: sqlite3.Connection, topic_id: str) -> dict[str, Any]:
        row = self._topic(conn, topic_id)
        resp = conn.execute("SELECT name, title FROM agents WHERE id = ?", (row["responsible_agent_id"],)).fetchone()
        participants = conn.execute(
            """SELECT p.agent_id, a.name, a.title, p.responsibility, p.added_at
               FROM topic_participants p JOIN agents a ON a.id = p.agent_id
               WHERE p.topic_id = ? ORDER BY a.name ASC""",
            (topic_id,),
        ).fetchall()
        links = conn.execute("SELECT id, kind, ref, label, created_at FROM topic_links WHERE topic_id = ? ORDER BY id ASC", (topic_id,)).fetchall()
        activity = conn.execute("SELECT seq, actor, type, payload, ts FROM topic_activity WHERE topic_id = ? ORDER BY seq ASC", (topic_id,)).fetchall()
        return {
            "id": row["id"],
            "title": row["title"],
            "purpose": row["purpose"],
            "completion_boundary": row["completion_boundary"],
            "responsible_agent_id": row["responsible_agent_id"],
            "responsible_name": resp["name"] if resp else "",
            "responsible_title": resp["title"] if resp else "",
            "status": row["status"],
            "brief": {
                "summary": row["brief_summary"],
                "facts": row["brief_facts"],
                "next": row["brief_next"],
                "limitations": row["brief_limitations"],
                "version": row["brief_version"],
                "updated_by": row["brief_updated_by"],
            },
            "waiting_on": row["waiting_on"],
            "result_ready_version": row["result_ready_version"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "closed_at": row["closed_at"],
            "participants": [
                {"agent_id": p["agent_id"], "name": p["name"], "title": p["title"], "responsibility": p["responsibility"], "added_at": p["added_at"]}
                for p in participants
            ],
            "links": [dict(lk) for lk in links],
            "activity": [{**dict(a), "payload": jload(a["payload"], {})} for a in activity],
        }

    # ---------------------------------------------------------------- queries
    def list(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        conn = self.db.read()
        if status and status not in TOPIC_STATUSES:
            raise BadRequest(f"status must be one of {', '.join(TOPIC_STATUSES)}")
        sql = """SELECT t.id, t.title, t.status, t.responsible_agent_id, a.name AS responsible_name, a.title AS responsible_title,
                        t.purpose, t.completion_boundary, t.brief_version, t.brief_summary, t.waiting_on, t.result_ready_version,
                        t.created_at, t.updated_at, t.closed_at,
                        (SELECT COUNT(*) FROM topic_participants p WHERE p.topic_id = t.id) AS participant_count,
                        (SELECT COUNT(*) FROM topic_activity x WHERE x.topic_id = t.id) AS activity_count
                 FROM topics t JOIN agents a ON a.id = t.responsible_agent_id"""
        params: list[Any] = []
        if status:
            sql += " WHERE t.status = ?"
            params.append(status)
        sql += " ORDER BY t.updated_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    def get(self, topic_id: str) -> dict[str, Any]:
        return self._detail(self.db.read(), topic_id)

    # ---------------------------------------------------------------- create
    def create(self, data: dict[str, Any], actor: str = "owner") -> dict[str, Any]:
        title = _text(data.get("title"), "title", 160, 3, required=True)
        purpose = _text(data.get("purpose"), "purpose", 1000, 3, required=True)
        completion = _text(data.get("completion_boundary"), "completion_boundary", 600, 3, required=True)
        waiting_on = _text(data.get("waiting_on"), "waiting_on", 500)
        brief_raw = data.get("brief") or {}
        if not isinstance(brief_raw, dict):
            raise BadRequest("brief must be an object")
        brief = {key: _text(brief_raw.get(key), f"brief.{key}", spec[2]) for key, spec in BRIEF_FIELDS.items()}
        raw_participants = data.get("participants") or []
        if not isinstance(raw_participants, list) or len(raw_participants) > 20:
            raise BadRequest("participants must be a list of at most 20 entries")
        with self.db.write() as conn:
            resp = self._agent(conn, data.get("responsible"))
            parsed_participants: list[tuple[sqlite3.Row, str]] = []
            seen: set[str] = set()
            for entry in raw_participants:
                if not isinstance(entry, dict):
                    raise BadRequest("each participant must be an object {agent, responsibility}")
                agent = self._agent(conn, entry.get("agent"))
                if agent["id"] == resp["id"] or agent["id"] in seen:
                    continue
                seen.add(agent["id"])
                parsed_participants.append((agent, _text(entry.get("responsibility"), "responsibility", 300)))
            topic_id = make_id("tpc")
            now = now_iso()
            status = "waiting" if waiting_on else "active"
            conn.execute(
                """INSERT INTO topics (id, title, purpose, completion_boundary, responsible_agent_id, status,
                                       brief_summary, brief_facts, brief_next, brief_limitations, brief_version, brief_updated_by,
                                       waiting_on, created_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)""",
                (topic_id, title, purpose, completion, resp["id"], status, brief["summary"], brief["facts"], brief["next"], brief["limitations"], actor, waiting_on, actor, now, now),
            )
            for agent, responsibility in parsed_participants:
                conn.execute("INSERT INTO topic_participants (topic_id, agent_id, responsibility, added_at) VALUES (?, ?, ?, ?)", (topic_id, agent["id"], responsibility, now))
            self._activity(conn, topic_id, actor, "topic.created", {"title": title, "responsible": resp["name"], "participants": [a["name"] for a, _ in parsed_participants]})
            if any(brief.values()):
                self._activity(conn, topic_id, actor, "brief.updated", {"version": 1, "summary_preview": truncate(brief["summary"], 160)})
            if waiting_on:
                self._activity(conn, topic_id, actor, "waiting.updated", {"waiting_on": waiting_on})
            append_audit(conn, actor, "topic.created", "topic", topic_id, {"title": title, "responsible": resp["name"], "participants": [a["name"] for a, _ in parsed_participants]})
            self._fts_sync(conn, topic_id)
            return self._detail(conn, topic_id)

    # ------------------------------------------------------------- mutations
    def update_meta(self, topic_id: str, data: dict[str, Any], actor: str = "owner") -> dict[str, Any]:
        with self.db.write() as conn:
            row = self._topic(conn, topic_id)
            title = _text(data["title"], "title", 160, 3, required=True) if "title" in data else row["title"]
            purpose = _text(data["purpose"], "purpose", 1000, 3, required=True) if "purpose" in data else row["purpose"]
            completion = _text(data["completion_boundary"], "completion_boundary", 600, 3, required=True) if "completion_boundary" in data else row["completion_boundary"]
            responsible_id = row["responsible_agent_id"]
            changed: list[str] = []
            if "responsible" in data:
                resp = self._agent(conn, data["responsible"])
                if resp["id"] != responsible_id:
                    responsible_id = resp["id"]
                    changed.append("responsible")
                    conn.execute("DELETE FROM topic_participants WHERE topic_id = ? AND agent_id = ?", (topic_id, responsible_id))
            for field, value in (("title", title), ("purpose", purpose), ("completion_boundary", completion)):
                if value != row[field if field != "completion_boundary" else "completion_boundary"]:
                    changed.append(field)
            if not changed:
                return self._detail(conn, topic_id)
            conn.execute(
                "UPDATE topics SET title = ?, purpose = ?, completion_boundary = ?, responsible_agent_id = ?, updated_at = ? WHERE id = ?",
                (title, purpose, completion, responsible_id, now_iso(), topic_id),
            )
            self._activity(conn, topic_id, actor, "topic.updated", {"fields": changed})
            append_audit(conn, actor, "topic.updated", "topic", topic_id, {"fields": changed})
            self._fts_sync(conn, topic_id)
            return self._detail(conn, topic_id)

    def _apply_brief(
        self,
        conn: sqlite3.Connection,
        topic_id: str,
        fields: dict[str, Any],
        actor: str,
        if_version: int | None = None,
    ) -> tuple[bool, int]:
        """Apply a brief update inside an existing write transaction. Returns (changed, new_version)."""
        row = self._topic(conn, topic_id)
        current = int(row["brief_version"])
        unknown = [key for key in fields if key not in BRIEF_FIELDS]
        if unknown:
            raise BadRequest(f"unknown brief field(s): {', '.join(sorted(unknown))}")
        if if_version is not None:
            if isinstance(if_version, bool) or not isinstance(if_version, int):
                raise BadRequest("if_version must be an integer")
            if if_version != current:
                raise Conflict(f"brief version mismatch: current is v{current}, got v{if_version}")
        updates: dict[str, str] = {}
        for key, value in fields.items():
            if key not in BRIEF_FIELDS or value is None:
                continue
            column = BRIEF_FIELDS[key][0]
            cleaned = _text(value, f"brief.{key}", BRIEF_FIELDS[key][2])
            if cleaned != row[column]:
                updates[column] = cleaned
        if not updates:
            return False, current
        new_version = current + 1
        sets = ", ".join(f"{col} = ?" for col in updates)
        conn.execute(
            f"UPDATE topics SET {sets}, brief_version = ?, brief_updated_by = ?, updated_at = ? WHERE id = ?",
            (*updates.values(), new_version, actor, now_iso(), topic_id),
        )
        summary_now = updates.get("brief_summary", row["brief_summary"])
        self._activity(conn, topic_id, actor, "brief.updated", {"version": new_version, "summary_preview": truncate(summary_now or "", 160)})
        append_audit(conn, actor, "topic.brief.updated", "topic", topic_id, {"version": new_version, "fields": sorted(k for k, (col, _, _) in BRIEF_FIELDS.items() if col in updates)})
        self._fts_sync(conn, topic_id)
        return True, new_version

    def update_brief(self, topic_id: str, data: dict[str, Any], actor: str = "owner", if_version: int | None = None) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise BadRequest("brief update must be an object")
        with self.db.write() as conn:
            self._apply_brief(conn, topic_id, data, actor, if_version)
            return self._detail(conn, topic_id)

    def _set_waiting(self, conn: sqlite3.Connection, topic_id: str, waiting_on: str, actor: str) -> None:
        row = self._topic(conn, topic_id)
        if row["status"] in ("resolved", "archived"):
            raise Conflict(f"cannot change waiting state of a {row['status']} topic; reopen it first")
        waiting = _text(waiting_on, "waiting_on", 500)
        status = "waiting" if waiting else "active"
        conn.execute("UPDATE topics SET waiting_on = ?, status = ?, updated_at = ? WHERE id = ?", (waiting, status, now_iso(), topic_id))
        self._activity(conn, topic_id, actor, "waiting.updated", {"waiting_on": waiting})
        append_audit(conn, actor, "topic.waiting.updated", "topic", topic_id, {"waiting_on": waiting})
        self._fts_sync(conn, topic_id)

    def set_waiting(self, topic_id: str, waiting_on: str, actor: str = "owner") -> dict[str, Any]:
        with self.db.write() as conn:
            self._set_waiting(conn, topic_id, waiting_on, actor)
            return self._detail(conn, topic_id)

    def _mark_result_ready(self, conn: sqlite3.Connection, topic_id: str, actor: str, note: str = "") -> dict[str, Any]:
        row = self._topic(conn, topic_id)
        if row["status"] == "archived":
            raise Conflict("cannot publish a result for an archived topic; reopen it first")
        if row["status"] == "resolved" and row["result_ready_version"] is not None:
            return self._detail(conn, topic_id)
        note = _text(note, "note", 2000)
        now = now_iso()
        conn.execute(
            "UPDATE topics SET status = 'resolved', result_ready_version = brief_version, waiting_on = '', closed_at = ?, updated_at = ? WHERE id = ?",
            (now, now, topic_id),
        )
        self._activity(conn, topic_id, actor, "result.ready", {"brief_version": row["brief_version"], "note": note})
        append_audit(conn, actor, "topic.result.ready", "topic", topic_id, {"brief_version": row["brief_version"], "note": truncate(note, 200)})
        self._fts_sync(conn, topic_id)
        return self._detail(conn, topic_id)

    def mark_result_ready(self, topic_id: str, note: str = "", actor: str = "owner") -> dict[str, Any]:
        with self.db.write() as conn:
            return self._mark_result_ready(conn, topic_id, actor, note)

    def set_status(self, topic_id: str, action: str, actor: str = "owner") -> dict[str, Any]:
        if action not in ("archive", "reopen"):
            raise BadRequest("action must be archive or reopen")
        with self.db.write() as conn:
            row = self._topic(conn, topic_id)
            now = now_iso()
            if action == "archive":
                if row["status"] == "archived":
                    return self._detail(conn, topic_id)
                conn.execute("UPDATE topics SET status = 'archived', waiting_on = '', closed_at = ?, updated_at = ? WHERE id = ?", (now, now, topic_id))
                self._activity(conn, topic_id, actor, "topic.archived", {})
                append_audit(conn, actor, "topic.archived", "topic", topic_id, {})
            else:
                if row["status"] not in ("archived", "resolved"):
                    raise Conflict(f"only archived or resolved topics can be reopened (status is {row['status']})")
                conn.execute("UPDATE topics SET status = 'active', closed_at = NULL, result_ready_version = NULL, updated_at = ? WHERE id = ?", (now, topic_id))
                self._activity(conn, topic_id, actor, "topic.reopened", {})
                append_audit(conn, actor, "topic.reopened", "topic", topic_id, {})
            self._fts_sync(conn, topic_id)
            return self._detail(conn, topic_id)

    # ---------------------------------------------------- participants & links
    def add_participant(self, topic_id: str, agent_ref: str, responsibility: str = "", actor: str = "owner") -> dict[str, Any]:
        responsibility = _text(responsibility, "responsibility", 300)
        with self.db.write() as conn:
            row = self._topic(conn, topic_id)
            agent = self._agent(conn, agent_ref)
            if agent["id"] == row["responsible_agent_id"]:
                raise BadRequest("the responsible agent is implicit and cannot also be a participant")
            count = conn.execute("SELECT COUNT(*) AS n FROM topic_participants WHERE topic_id = ?", (topic_id,)).fetchone()["n"]
            existing = conn.execute("SELECT 1 FROM topic_participants WHERE topic_id = ? AND agent_id = ?", (topic_id, agent["id"])).fetchone()
            if existing is None and count >= 20:
                raise BadRequest("a topic can have at most 20 participants")
            conn.execute(
                """INSERT INTO topic_participants (topic_id, agent_id, responsibility, added_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(topic_id, agent_id) DO UPDATE SET responsibility = excluded.responsibility""",
                (topic_id, agent["id"], responsibility, now_iso()),
            )
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now_iso(), topic_id))
            self._activity(conn, topic_id, actor, "participant.added" if existing is None else "participant.updated", {"agent": agent["name"], "responsibility": responsibility})
            append_audit(conn, actor, "topic.participant.added", "topic", topic_id, {"agent": agent["name"], "responsibility": responsibility})
            return self._detail(conn, topic_id)

    def remove_participant(self, topic_id: str, agent_ref: str, actor: str = "owner") -> dict[str, Any]:
        with self.db.write() as conn:
            self._topic(conn, topic_id)
            agent = self._agent(conn, agent_ref)
            cur = conn.execute("DELETE FROM topic_participants WHERE topic_id = ? AND agent_id = ?", (topic_id, agent["id"]))
            if cur.rowcount == 0:
                raise NotFound(f"{agent['name']} is not a participant of this topic")
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now_iso(), topic_id))
            self._activity(conn, topic_id, actor, "participant.removed", {"agent": agent["name"]})
            append_audit(conn, actor, "topic.participant.removed", "topic", topic_id, {"agent": agent["name"]})
            return self._detail(conn, topic_id)

    def add_link(self, topic_id: str, kind: str, ref: str, label: str = "", actor: str = "owner") -> dict[str, Any]:
        if kind not in LINK_KINDS:
            raise BadRequest(f"link kind must be one of {', '.join(LINK_KINDS)}")
        ref = _text(ref, "ref", 600, 1, required=True)
        label = _text(label, "label", 200)
        with self.db.write() as conn:
            self._topic(conn, topic_id)
            count = conn.execute("SELECT COUNT(*) AS n FROM topic_links WHERE topic_id = ?", (topic_id,)).fetchone()["n"]
            if count >= 50:
                raise BadRequest("a topic can have at most 50 links")
            cur = conn.execute("INSERT INTO topic_links (topic_id, kind, ref, label, created_at) VALUES (?, ?, ?, ?, ?)", (topic_id, kind, ref, label, now_iso()))
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now_iso(), topic_id))
            self._activity(conn, topic_id, actor, "link.added", {"kind": kind, "ref": ref, "label": label})
            append_audit(conn, actor, "topic.link.added", "topic", topic_id, {"kind": kind, "ref": ref, "label": label})
            detail = self._detail(conn, topic_id)
            detail["added_link_id"] = cur.lastrowid
            return detail

    def remove_link(self, topic_id: str, link_id: int, actor: str = "owner") -> dict[str, Any]:
        with self.db.write() as conn:
            self._topic(conn, topic_id)
            row = conn.execute("SELECT * FROM topic_links WHERE topic_id = ? AND id = ?", (topic_id, int(link_id))).fetchone()
            if row is None:
                raise NotFound(f"link {link_id} not found on this topic")
            conn.execute("DELETE FROM topic_links WHERE id = ?", (row["id"],))
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now_iso(), topic_id))
            self._activity(conn, topic_id, actor, "link.removed", {"kind": row["kind"], "ref": row["ref"]})
            append_audit(conn, actor, "topic.link.removed", "topic", topic_id, {"link_id": row["id"], "kind": row["kind"], "ref": row["ref"]})
            return self._detail(conn, topic_id)

    # ------------------------------------------------------------- agent tool
    def agent_update(self, topic_id: str, agent_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Apply a topic_update tool call on behalf of an agent (participant or responsible)."""
        brief = payload.get("brief")
        note = payload.get("note")
        waiting_on = payload.get("waiting_on")
        result_ready = payload.get("result_ready")
        if_version = payload.get("if_version")
        if brief is not None and not isinstance(brief, dict):
            raise BadRequest("brief must be an object")
        if brief is None and note is None and waiting_on is None and result_ready is None:
            raise BadRequest("nothing to update: provide brief, waiting_on, result_ready or note")
        with self.db.write() as conn:
            topic = self._topic(conn, topic_id)
            agent = self._agent(conn, agent_name)
            is_responsible = agent["id"] == topic["responsible_agent_id"]
            if not is_responsible:
                part = conn.execute("SELECT 1 FROM topic_participants WHERE topic_id = ? AND agent_id = ?", (topic_id, agent["id"])).fetchone()
                if part is None:
                    raise TopicPolicyError(f"agent {agent_name!r} is not a participant of topic {topic_id!r}")
                if brief is not None or waiting_on is not None or result_ready:
                    raise TopicPolicyError("only the responsible agent may update the brief, waiting state or publish a result")
            if topic["status"] in ("archived", "resolved") and (brief is not None or waiting_on is not None or result_ready):
                raise Conflict(f"topic is {topic['status']}; ask the owner to reopen it before updating")
            if if_version is not None and int(if_version) != int(topic["brief_version"]):
                raise Conflict(f"brief version mismatch: current is v{topic['brief_version']}, got v{if_version}")
            if brief is not None:
                self._apply_brief(conn, topic_id, brief, agent["name"], if_version)
            if waiting_on is not None:
                self._set_waiting(conn, topic_id, str(waiting_on), agent["name"])
            if result_ready:
                self._mark_result_ready(conn, topic_id, agent["name"], str(note or ""))
            elif note is not None:
                text = _text(note, "note", 2000)
                if text:
                    self._activity(conn, topic_id, agent["name"], "note", {"text": text})
                    append_audit(conn, agent["name"], "topic.note", "topic", topic_id, {"text": truncate(text, 200)})
            conn.execute("UPDATE topics SET updated_at = ? WHERE id = ?", (now_iso(), topic_id))
            detail = self._detail(conn, topic_id)
            return {
                "topic_id": detail["id"],
                "title": detail["title"],
                "status": detail["status"],
                "brief_version": detail["brief"]["version"],
                "result_ready_version": detail["result_ready_version"],
                "waiting_on": detail["waiting_on"],
            }
