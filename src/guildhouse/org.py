"""Reporting lines and collaboration groups (the organizational layer)."""

from __future__ import annotations

import sqlite3
from typing import Any

from .audit import append_audit
from .db import Database
from .service import BadRequest, Conflict, NotFound
from .util import make_id, now_iso


class OrgService:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- agents
    @staticmethod
    def _agent(conn: sqlite3.Connection, ref: Any) -> sqlite3.Row:
        if not isinstance(ref, str) or not ref.strip():
            raise BadRequest("agent reference must be a non-empty name or id")
        row = conn.execute("SELECT * FROM agents WHERE id = ? OR name = ?", (ref.strip(), ref.strip())).fetchone()
        if row is None:
            raise NotFound(f"agent {ref!r} not found")
        return row

    # ------------------------------------------------------------- relations
    def relations(self) -> list[dict[str, Any]]:
        rows = self.db.read().execute(
            """SELECT r.id, r.parent_agent_id, p.name AS parent_name, p.title AS parent_title,
                      r.child_agent_id, c.name AS child_name, c.title AS child_title, r.created_at
               FROM org_relations r
               JOIN agents p ON p.id = r.parent_agent_id
               JOIN agents c ON c.id = r.child_agent_id
               ORDER BY p.name ASC, c.name ASC"""
        ).fetchall()
        return [dict(r) for r in rows]

    def add_relation(self, parent_ref: str, child_ref: str) -> dict[str, Any]:
        with self.db.write() as conn:
            parent = self._agent(conn, parent_ref)
            child = self._agent(conn, child_ref)
            if parent["id"] == child["id"]:
                raise BadRequest("an agent cannot report to itself")
            existing = conn.execute("SELECT * FROM org_relations WHERE child_agent_id = ?", (child["id"],)).fetchone()
            if existing is not None:
                if existing["parent_agent_id"] == parent["id"]:
                    return {"id": existing["id"], "created": False}
                raise Conflict(f"{child['name']} already reports to another agent; remove that reporting line first")
            # Cycle check: walking up from the proposed parent must never reach the child.
            # A visited set bounds the walk by the number of agents, not by a fixed cap.
            cur: str | None = parent["id"]
            visited: set[str] = set()
            while cur is not None and cur not in visited:
                visited.add(cur)
                up = conn.execute("SELECT parent_agent_id FROM org_relations WHERE child_agent_id = ?", (cur,)).fetchone()
                if up is None:
                    break
                if up["parent_agent_id"] == child["id"]:
                    raise Conflict("this reporting line would create a cycle")
                cur = up["parent_agent_id"]
            rel_id = make_id("rel")
            now = now_iso()
            conn.execute(
                "INSERT INTO org_relations (id, parent_agent_id, child_agent_id, created_at) VALUES (?, ?, ?, ?)",
                (rel_id, parent["id"], child["id"], now),
            )
            append_audit(conn, "owner", "org.relation.created", "relation", rel_id, {"parent": parent["name"], "child": child["name"]})
            return {"id": rel_id, "created": True}

    def remove_relation(self, relation_id: str) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM org_relations WHERE id = ?", (relation_id,)).fetchone()
            if row is None:
                raise NotFound(f"reporting line {relation_id!r} not found")
            conn.execute("DELETE FROM org_relations WHERE id = ?", (relation_id,))
            append_audit(conn, "owner", "org.relation.removed", "relation", relation_id, {"parent_id": row["parent_agent_id"], "child_id": row["child_agent_id"]})
            return {"removed": relation_id}

    # ---------------------------------------------------------------- groups
    def _group_payload(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        members = conn.execute(
            """SELECT m.agent_id, a.name, a.title, m.responsibility, m.added_at
               FROM group_members m JOIN agents a ON a.id = m.agent_id
               WHERE m.group_id = ? ORDER BY a.name ASC""",
            (row["id"],),
        ).fetchall()
        return {
            "id": row["id"],
            "name": row["name"],
            "purpose": row["purpose"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "members": [dict(m) for m in members],
        }

    def groups(self) -> list[dict[str, Any]]:
        conn = self.db.read()
        rows = conn.execute("SELECT * FROM collaboration_groups ORDER BY name ASC").fetchall()
        return [self._group_payload(conn, r) for r in rows]

    def get_group(self, group_id: str) -> dict[str, Any]:
        conn = self.db.read()
        row = conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone()
        if row is None:
            raise NotFound(f"group {group_id!r} not found")
        return self._group_payload(conn, row)

    @staticmethod
    def _clean_group_name(value: Any) -> str:
        name = str(value or "").strip()
        if len(name) < 2 or len(name) > 80:
            raise BadRequest("group name must be 2-80 characters")
        return name

    def create_group(self, data: dict[str, Any]) -> dict[str, Any]:
        name = self._clean_group_name(data.get("name"))
        purpose = str(data.get("purpose") or "").strip()[:500]
        with self.db.write() as conn:
            if conn.execute("SELECT 1 FROM collaboration_groups WHERE name = ?", (name,)).fetchone():
                raise Conflict(f"group name {name!r} is already taken")
            gid = make_id("grp")
            now = now_iso()
            conn.execute("INSERT INTO collaboration_groups (id, name, purpose, created_at, updated_at) VALUES (?, ?, ?, ?, ?)", (gid, name, purpose, now, now))
            append_audit(conn, "owner", "group.created", "group", gid, {"name": name})
            return self._group_payload(conn, conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (gid,)).fetchone())

    def update_group(self, group_id: str, data: dict[str, Any]) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone()
            if row is None:
                raise NotFound(f"group {group_id!r} not found")
            name = self._clean_group_name(data["name"]) if "name" in data else row["name"]
            purpose = str(data["purpose"]).strip()[:500] if "purpose" in data else row["purpose"]
            if name != row["name"] and conn.execute("SELECT 1 FROM collaboration_groups WHERE name = ? AND id != ?", (name, group_id)).fetchone():
                raise Conflict(f"group name {name!r} is already taken")
            now = now_iso()
            conn.execute("UPDATE collaboration_groups SET name = ?, purpose = ?, updated_at = ? WHERE id = ?", (name, purpose, now, group_id))
            append_audit(conn, "owner", "group.updated", "group", group_id, {"name": name, "purpose": purpose})
            return self._group_payload(conn, conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone())

    def delete_group(self, group_id: str) -> dict[str, Any]:
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone()
            if row is None:
                raise NotFound(f"group {group_id!r} not found")
            conn.execute("DELETE FROM collaboration_groups WHERE id = ?", (group_id,))
            append_audit(conn, "owner", "group.deleted", "group", group_id, {"name": row["name"]})
            return {"removed": group_id}

    def add_group_member(self, group_id: str, agent_ref: str, responsibility: str = "") -> dict[str, Any]:
        responsibility = str(responsibility or "").strip()[:300]
        with self.db.write() as conn:
            group = conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone()
            if group is None:
                raise NotFound(f"group {group_id!r} not found")
            agent = self._agent(conn, agent_ref)
            now = now_iso()
            conn.execute(
                """INSERT INTO group_members (group_id, agent_id, responsibility, added_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(group_id, agent_id) DO UPDATE SET responsibility = excluded.responsibility""",
                (group_id, agent["id"], responsibility, now),
            )
            conn.execute("UPDATE collaboration_groups SET updated_at = ? WHERE id = ?", (now, group_id))
            append_audit(conn, "owner", "group.member.added", "group", group_id, {"agent": agent["name"], "responsibility": responsibility})
            return self._group_payload(conn, conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone())

    def remove_group_member(self, group_id: str, agent_ref: str) -> dict[str, Any]:
        with self.db.write() as conn:
            group = conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone()
            if group is None:
                raise NotFound(f"group {group_id!r} not found")
            agent = self._agent(conn, agent_ref)
            cur = conn.execute("DELETE FROM group_members WHERE group_id = ? AND agent_id = ?", (group_id, agent["id"]))
            if cur.rowcount == 0:
                raise NotFound(f"{agent['name']} is not a member of this group")
            conn.execute("UPDATE collaboration_groups SET updated_at = ? WHERE id = ?", (now_iso(), group_id))
            append_audit(conn, "owner", "group.member.removed", "group", group_id, {"agent": agent["name"]})
            return self._group_payload(conn, conn.execute("SELECT * FROM collaboration_groups WHERE id = ?", (group_id,)).fetchone())
