"""Tests for v0.2 organisation (reporting lines, groups) and Topics."""

from __future__ import annotations

import sqlite3

import httpx
import pytest

from guildhouse import api as api_mod
from guildhouse.db import Database
from guildhouse.migrations import SCHEMA_VERSION
from guildhouse.org import OrgService
from guildhouse.prove import (
    BASE_FILES,
    Env,
    agent_spec,
    call,
    calls,
    check,
    final,
    wait_run,
)
from guildhouse.service import BadRequest, Conflict, NotFound
from guildhouse.topics import TopicPolicyError, TopicService

# ---------------------------------------------------------------- migration


def test_migration_v1_to_v2_and_fresh_schema(tmp_path):
    from pathlib import Path

    v1_sql = (Path(__file__).parent / "fixtures" / "schema_v1.sql").read_text(encoding="utf-8")
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(v1_sql)
    conn.execute("PRAGMA user_version = 1")
    conn.execute("INSERT INTO agents (id, name, title, status, created_at, updated_at) VALUES ('a', 'legacy', 'L', 'active', 't', 't')")
    conn.execute("INSERT INTO messages (id, agent_id, sender_kind, subject, body, status, created_at) VALUES ('m', 'a', 'human', 's', 'b', 'queued', 't')")
    conn.commit()
    conn.close()

    db = Database(path)
    version = db.read().execute("PRAGMA user_version").fetchone()[0]
    assert version == SCHEMA_VERSION == 10
    cols = {r["name"] for r in db.read().execute("PRAGMA table_info(messages)").fetchall()}
    assert "topic_id" in cols
    tables = {r["name"] for r in db.read().execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"topics", "topic_participants", "topic_activity", "topic_links", "org_relations", "collaboration_groups", "group_members", "gateway_threads", "gateway_keys", "gateway_calls"} <= tables
    assert db.fetchone("SELECT body FROM messages WHERE id = 'm'")["body"] == "b"  # existing data preserved
    # Reopening is a no-op.
    db.close()
    db2 = Database(path)
    assert db2.read().execute("PRAGMA user_version").fetchone()[0] == 10
    msg_cols = {r["name"] for r in db2.read().execute("PRAGMA table_info(messages)").fetchall()}
    assert {"topic_id", "chain_id", "chain_hop", "source_run_id", "origin", "origin_ref", "occurrence_key", "budget_cap_usd"} <= msg_cols
    tables2 = {r["name"] for r in db2.read().execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"schedules", "triggers", "channels", "memberships", "inbox_messages", "outbox_messages", "channel_addresses", "channel_candidates"} <= tables2
    db2.close()


# ---------------------------------------------------------------------- org


async def test_org_relations_and_groups():
    scripts = {"noop": lambda m, t: final("ok")}
    agents = [agent_spec(n, "noop") for n in ("alpha", "bravo", "charlie")]
    async with Env("o-org", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        org: OrgService = state.org
        check(org.relations() == [] and org.groups() == [], "fresh org should be empty")
        r1 = org.add_relation("alpha", "bravo")
        check(r1["created"] is True, "relation not created")
        r_again = org.add_relation("alpha", "bravo")
        check(r_again["created"] is False and r_again["id"] == r1["id"], "relation add should be idempotent")
        with pytest.raises(BadRequest):
            org.add_relation("alpha", "alpha")
        with pytest.raises(Conflict):
            org.add_relation("bravo", "alpha")  # cycle alpha→bravo→alpha
        org.add_relation("bravo", "charlie")
        with pytest.raises(Conflict):
            org.add_relation("alpha", "charlie")  # charlie already reports to bravo
        rels = org.relations()
        check(len(rels) == 2 and {(r["parent_name"], r["child_name"]) for r in rels} == {("alpha", "bravo"), ("bravo", "charlie")}, f"relations {rels}")
        org.remove_relation(r1["id"])
        with pytest.raises(NotFound):
            org.remove_relation("rel_missing")
        check(len(org.relations()) == 1, "relation not removed")

        g = org.create_group({"name": "release-crew", "purpose": "Ship releases"})
        with pytest.raises(Conflict):
            org.create_group({"name": "release-crew"})
        g = org.add_group_member(g["id"], "alpha", "release manager")
        g = org.add_group_member(g["id"], "bravo", "verifier")
        g = org.add_group_member(g["id"], "alpha", "release owner")  # upsert responsibility
        check(len(g["members"]) == 2 and next(m for m in g["members"] if m["name"] == "alpha")["responsibility"] == "release owner", "member upsert failed")
        g = org.update_group(g["id"], {"purpose": "Ship releases safely"})
        check(g["purpose"] == "Ship releases safely", "group update failed")
        g = org.remove_group_member(g["id"], "bravo")
        check([m["name"] for m in g["members"]] == ["alpha"], "member removal failed")
        with pytest.raises(NotFound):
            org.remove_group_member(g["id"], "bravo")
        # API surface
        app = api_mod.create_app(state, manage_lifespan=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {env.cfg.token}"}
            team = (await client.get("/api/v1/team", headers=auth)).json()
            check(len(team["relations"]) == 1 and len(team["groups"]) == 1, "team endpoint mismatch")
            r = await client.post("/api/v1/team/relations", headers=auth, json={"parent": "alpha", "child": "charlie"})
            check(r.status_code == 409, f"cycle should be 409, got {r.status_code}")
            r = await client.post("/api/v1/team/groups", headers=auth, json={"name": "audit-pod", "purpose": "Quarterly audit"})
            check(r.status_code == 201, r.text)
            gid = r.json()["id"]
            r = await client.post(f"/api/v1/team/groups/{gid}/members", headers=auth, json={"agent": "charlie", "responsibility": "sampler"})
            check(r.status_code == 201 and r.json()["members"][0]["name"] == "charlie", "group member API failed")
            r = await client.delete(f"/api/v1/team/groups/{gid}", headers=auth)
            check(r.status_code == 200, "group delete failed")


# ------------------------------------------------------------------- topics


async def test_topic_service_lifecycle_and_permissions():
    scripts = {"noop": lambda m, t: final("ok")}
    agents = [agent_spec(n, "noop") for n in ("lead", "helper", "auditor", "outsider")]
    async with Env("o-topics", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        topics: TopicService = state.topics
        t = topics.create(
            {
                "title": "Release 0.2 readiness",
                "purpose": "Coordinate readiness checks for the 0.2 release.",
                "completion_boundary": "Lead publishes a verified readiness brief.",
                "responsible": "lead",
                "participants": [{"agent": "helper", "responsibility": "runs the checklist"}, {"agent": "auditor", "responsibility": "audits evidence"}],
                "brief": {"summary": "Kickoff: candidates not yet verified.", "next": "Collect checklist results."},
            }
        )
        tid = t["id"]
        check(t["status"] == "active" and t["brief"]["version"] == 1, "initial topic state wrong")
        check(t["responsible_name"] == "lead" and len(t["participants"]) == 2, "participants wrong")
        check([a["type"] for a in t["activity"]] == ["topic.created", "brief.updated"], f"activity {t['activity']}")
        check([a["seq"] for a in t["activity"]] == [1, 2], "activity seq not contiguous")

        # optimistic brief versioning
        with pytest.raises(Conflict):
            topics.update_brief(tid, {"summary": "stale write"}, if_version=2)
        t2 = topics.update_brief(tid, {"summary": "Checklist half done", "facts": "helper verified src/queue.py"}, if_version=1)
        check(t2["brief"]["version"] == 2 and t2["brief"]["updated_by"] == "owner", "brief v2 wrong")
        with pytest.raises(BadRequest):
            topics.update_brief(tid, {"bogus": "x"})

        # agent tool permissions
        with pytest.raises(TopicPolicyError):
            topics.agent_update(tid, "outsider", {"note": "hi"})
        with pytest.raises(TopicPolicyError):
            topics.agent_update(tid, "helper", {"brief": {"summary": "participant overwrite"}})
        with pytest.raises(TopicPolicyError):
            topics.agent_update(tid, "helper", {"result_ready": True})
        r = topics.agent_update(tid, "helper", {"note": "checklist step 1 complete"})
        check(r["brief_version"] == 2 and r["status"] == "active", f"helper note result {r}")
        with pytest.raises(Conflict):
            topics.agent_update(tid, "lead", {"brief": {"summary": "wrong base"}, "if_version": 1})
        r = topics.agent_update(tid, "lead", {"brief": {"summary": "Checklist complete", "next": "Auditor signs off"}, "if_version": 2})
        check(r["brief_version"] == 3, f"lead brief update {r}")
        r = topics.agent_update(tid, "lead", {"waiting_on": "auditor sign-off"})
        check(r["status"] == "waiting" and r["waiting_on"] == "auditor sign-off", "waiting state wrong")
        # result ready may include a brief bump + note in one call
        r = topics.agent_update(tid, "lead", {"brief": {"summary": "Ready: verified by auditor", "limitations": "staging only"}, "result_ready": True, "note": "sign-off attached", "if_version": 3})
        check(r["status"] == "resolved" and r["brief_version"] == 4 and r["result_ready_version"] == 4, f"result ready {r}")
        detail = topics.get(tid)
        check(detail["waiting_on"] == "" and detail["closed_at"], "resolved topic not closed")
        check(any(a["type"] == "result.ready" and a["payload"]["note"] == "sign-off attached" for a in detail["activity"]), "result.ready activity missing")
        with pytest.raises(Conflict):
            topics.agent_update(tid, "lead", {"waiting_on": "more"})
        # archive / reopen
        detail = topics.set_status(tid, "archive")
        check(detail["status"] == "archived", "archive failed")
        with pytest.raises(Conflict):
            topics.agent_update(tid, "lead", {"brief": {"summary": "edit after archive"}})
        detail = topics.set_status(tid, "reopen")
        check(detail["status"] == "active" and detail["result_ready_version"] is None and detail["closed_at"] is None, "reopen failed")
        with pytest.raises(Conflict):
            topics.set_status(tid, "reopen")

        # links + participants
        detail = topics.add_link(tid, "run", "run_abc", "evidence run")
        link_id = detail["added_link_id"]
        check(detail["links"][0]["ref"] == "run_abc", "link missing")
        with pytest.raises(BadRequest):
            topics.add_link(tid, "bogus", "x")
        detail = topics.remove_link(tid, link_id)
        check(detail["links"] == [], "link not removed")
        detail = topics.add_participant(tid, "outsider", "extra eyes")
        check(any(p["name"] == "outsider" for p in detail["participants"]), "participant add failed")
        detail = topics.remove_participant(tid, "outsider")
        check(all(p["name"] != "outsider" for p in detail["participants"]), "participant remove failed")
        with pytest.raises(BadRequest):
            topics.add_participant(tid, "lead", "self")
        with pytest.raises(BadRequest):
            topics.set_waiting(tid, "x" * 600)

        # list + FTS search
        listed = topics.list()
        check(len(listed) == 1 and listed[0]["id"] == tid and listed[0]["participant_count"] == 2, "topic list wrong")
        hits = state.service.search("Kickoff")  # replaced summary; only facts/other fields indexed now
        check(all(h["kind"] == "topic" for h in hits), "search kind mismatch")
        hits = state.service.search("verified by auditor")
        check(any(h["kind"] == "topic" and h["ref_id"] == tid for h in hits), f"topic not searchable: {hits}")

        # API surface
        app = api_mod.create_app(state, manage_lifespan=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {env.cfg.token}"}
            r = await client.post(
                "/api/v1/topics",
                headers=auth,
                json={"title": "API topic", "purpose": "Exercise the HTTP topic API", "completion_boundary": "result ready", "responsible": "lead"},
            )
            check(r.status_code == 201, r.text)
            api_tid = r.json()["id"]
            r = await client.post(f"/api/v1/topics/{api_tid}/brief", headers=auth, json={"summary": "first brief", "if_version": 1})
            check(r.status_code == 200 and r.json()["brief"]["version"] == 2, r.text)
            r = await client.post(f"/api/v1/topics/{api_tid}/brief", headers=auth, json={"summary": "stale", "if_version": 1})
            check(r.status_code == 409, f"stale brief should be 409, got {r.status_code}")
            r = await client.post(f"/api/v1/topics/{api_tid}/waiting", headers=auth, json={"waiting_on": "CI"})
            check(r.status_code == 200 and r.json()["status"] == "waiting", r.text)
            r = await client.post(f"/api/v1/topics/{api_tid}/result", headers=auth, json={"note": "done"})
            check(r.status_code == 200 and r.json()["status"] == "resolved", r.text)
            r = await client.get("/api/v1/topics", params={"status": "resolved"}, headers=auth)
            check(r.status_code == 200 and any(x["id"] == api_tid for x in r.json()["topics"]), "topic list API failed")
            r = await client.post(f"/api/v1/topics/{api_tid}/participants", headers=auth, json={"agent": "helper", "responsibility": "reviewer"})
            check(r.status_code == 201 and len(r.json()["participants"]) == 1, r.text)
            r = await client.post(f"/api/v1/topics/{api_tid}/links", headers=auth, json={"kind": "url", "ref": "https://example.test/pr/1", "label": "PR"})
            check(r.status_code == 201 and r.json()["links"][0]["kind"] == "url", r.text)
            r = await client.get(f"/api/v1/topics/{api_tid}", headers=auth)
            check(r.status_code == 200 and r.json()["id"] == api_tid, "topic get API failed")


async def test_topic_update_tool_roundtrip_in_runs():
    scripts = {"t-helper": lambda m, t: final("placeholder"), "t-lead": lambda m, t: final("placeholder"), "t-outsider": lambda m, t: final("placeholder")}
    agents = [
        agent_spec("lead", "t-lead", tools=["topic_update"]),
        agent_spec("helper", "t-helper", tools=["topic_update"]),
        agent_spec("outsider", "t-outsider", tools=["topic_update"]),
    ]
    async with Env("o-tool", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        topic = state.topics.create(
            {
                "title": "Tool roundtrip topic",
                "purpose": "Prove agents can update topics through the tool",
                "completion_boundary": "Lead publishes result_ready",
                "responsible": "lead",
                "participants": [{"agent": "helper", "responsibility": "notes"}],
                "brief": {"summary": "v1 brief"},
            }
        )
        tid = topic["id"]

        def helper2(messages, tools):
            t = sum(1 for m in messages if m.get("role") == "assistant")
            if t == 0:
                return calls(
                    ("topic_update", {"topic_id": tid, "note": "helper note from tool"}),
                    ("topic_update", {"topic_id": tid, "brief": {"summary": "participant trying to overwrite"}}),
                )
            return final("helper finished")

        def lead2(messages, tools):
            t = sum(1 for m in messages if m.get("role") == "assistant")
            if t == 0:
                return call("topic_update", {"topic_id": tid, "brief": {"summary": "Lead brief v2 from tool"}, "if_version": 1, "waiting_on": "external review"})
            if t == 1:
                return call("topic_update", {"topic_id": tid, "brief": {"summary": "Lead brief v3"}, "if_version": 2, "result_ready": True, "note": "result published"})
            return final("lead finished")

        def outsider2(messages, tools):
            t = sum(1 for m in messages if m.get("role") == "assistant")
            if t == 0:
                return call("topic_update", {"topic_id": tid, "note": "not a member"})
            return final("outsider finished")

        state.router.register_mock({"t-helper": helper2, "t-lead": lead2, "t-outsider": outsider2})

        out_h = state.service.assign("helper", "Add a note to the topic and try an illegal brief edit.")
        state.wake()
        dh = await wait_run(state, out_h["run_id"])
        check(dh["run"]["status"] == "completed", f"helper run {dh['run']['status']}")
        denied = [e for e in dh["events"] if e["type"] == "policy.denied"]
        check(len(denied) == 1 and "only the responsible agent" in denied[0]["payload"]["reason"], f"helper denial wrong: {denied}")
        detail = state.topics.get(tid)
        check(detail["brief"]["version"] == 1 and detail["brief"]["summary"] == "v1 brief", "helper changed the brief")
        check(any(a["type"] == "note" and a["actor"] == "helper" for a in detail["activity"]), "helper note missing")

        out_l = state.service.assign("lead", "Update the brief, wait, then publish result ready.")
        state.wake()
        dl = await wait_run(state, out_l["run_id"])
        check(dl["run"]["status"] == "completed", f"lead run {dl['run']['status']}")
        detail = state.topics.get(tid)
        check(
            detail["status"] == "resolved" and detail["brief"]["version"] == 3 and detail["result_ready_version"] == 3,
            f"tool lifecycle failed: {detail['status']} v{detail['brief']['version']} rr{detail['result_ready_version']}",
        )
        check(any(e["type"] == "topic.updated" for e in dl["events"]), "topic.updated event missing")
        check([a["seq"] for a in detail["activity"]] == list(range(1, len(detail["activity"]) + 1)), "activity seq broken")

        out_o = state.service.assign("outsider", "Try to post a note to a topic you do not belong to.")
        state.wake()
        do = await wait_run(state, out_o["run_id"])
        check(do["run"]["status"] == "completed", "outsider run failed")
        denied_o = [e for e in do["events"] if e["type"] == "policy.denied"]
        check(len(denied_o) == 1 and "not a participant" in denied_o[0]["payload"]["reason"], f"outsider denial wrong: {denied_o}")
        check(state.service.search("Lead brief v3"), "resolved brief should be indexed")
        check(state.service.audit_verify()["ok"], "audit broken")
