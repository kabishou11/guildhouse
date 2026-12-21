"""Tests for schedules and triggers (v0.2 automations)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from guildhouse import api as api_mod
from guildhouse.automations import (
    WebhookAuthError,
    evaluate_conditions,
    next_run_after,
    normalize_cron,
    prepare_github_events,
    render_prompt,
    sign_body,
)
from guildhouse.prove import (
    BASE_FILES,
    Env,
    agent_spec,
    check,
    final,
    wait_run,
    wait_until,
)
from guildhouse.service import BadRequest, Conflict, NotFound

# --------------------------------------------------------------- cron math


def test_cron_math_and_validation():
    assert normalize_cron("*/5 * * * *", "UTC") == ("*/5 * * * *", "UTC")
    assert next_run_after("*/5 * * * *", "UTC", "2026-12-21T12:03:00.000Z") == "2026-12-21T12:05:00.000Z"
    # 09:00 Asia/Shanghai == 01:00 UTC
    assert next_run_after("0 9 * * *", "Asia/Shanghai", "2026-12-20T16:30:00.000Z") == "2026-12-21T01:00:00.000Z"
    for bad in ("not a cron", "", "* * *", "61 * * * *"):
        with pytest.raises(BadRequest):
            normalize_cron(bad, "UTC")
    with pytest.raises(BadRequest):
        normalize_cron("* * * * *", "Mars/Olympus")


def test_template_and_condition_helpers():
    ctx = {"action": "opened", "actor": {"login": "alice"}, "repo": "acme/demo", "number": 7, "payload": {"x": 1}}
    rendered = render_prompt("PR #{number} by {actor.login} in {repo}: {action} {missing}", ctx)
    assert rendered == "PR #7 by alice in acme/demo: opened {missing}"
    assert evaluate_conditions([], ctx)
    assert evaluate_conditions([{"path": "action", "equals": "opened"}], ctx)
    assert not evaluate_conditions([{"path": "action", "in": ["closed"]}], ctx)
    assert evaluate_conditions([{"path": "actor.login", "exists": True}], ctx)
    assert not evaluate_conditions([{"path": "actor.email", "exists": True}], ctx)


def test_prepare_github_events_filters_pull_requests():
    cfg = {"repo": "acme/demo", "base_branch": "main", "label": "bug", "draft": False}
    items = [
        {"number": 1, "title": "Good PR", "updated_at": "2026-12-21T00:00:00Z", "html_url": "https://x/1", "base": {"ref": "main"}, "head": {"ref": "feat-1"}, "user": {"login": "alice"}, "labels": [{"name": "bug"}], "draft": False},
        {"number": 2, "title": "Wrong base", "updated_at": "2026-12-21T00:00:00Z", "base": {"ref": "develop"}, "head": {"ref": "feat-2"}, "labels": [{"name": "bug"}], "draft": False},
        {"number": 3, "title": "No label", "updated_at": "2026-12-21T00:00:00Z", "base": {"ref": "main"}, "head": {"ref": "feat-3"}, "labels": [], "draft": False},
        {"number": 4, "title": "Draft", "updated_at": "2026-12-21T00:00:00Z", "base": {"ref": "main"}, "head": {"ref": "feat-4"}, "labels": [{"name": "bug"}], "draft": True},
    ]
    events = prepare_github_events("github_pull_request", cfg, {"items": items})
    assert len(events) == 1 and events[0]["key"] == "pull:1" and events[0]["marker"] == "2026-12-21T00:00:00Z"
    assert events[0]["context"]["number"] == 1 and events[0]["context"]["author"] == "alice"


def test_prepare_github_events_filters_workflow_runs():
    cfg = {"repo": "acme/demo", "workflow": "ci.yml", "branch": "main", "conclusions": ["failure", "timed_out"]}
    runs = [
        {"id": 10, "run_attempt": 1, "name": "CI", "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "failure", "head_branch": "main", "updated_at": "t1", "html_url": "https://x/run/10"},
        {"id": 11, "run_attempt": 1, "name": "CI", "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "success", "head_branch": "main", "updated_at": "t1"},
        {"id": 12, "run_attempt": 1, "name": "CI", "path": ".github/workflows/ci.yml", "status": "in_progress", "conclusion": None, "head_branch": "main", "updated_at": "t1"},
        {"id": 13, "run_attempt": 2, "name": "Other", "path": ".github/workflows/other.yml", "status": "completed", "conclusion": "failure", "head_branch": "main", "updated_at": "t1"},
        {"id": 14, "run_attempt": 1, "name": "CI", "path": ".github/workflows/ci.yml", "status": "completed", "conclusion": "timed_out", "head_branch": "feature", "updated_at": "t1"},
    ]
    events = prepare_github_events("github_workflow_run", cfg, {"items": runs})
    assert len(events) == 1 and events[0]["key"] == "run:10" and events[0]["occurrence"] == "run:10:1"
    assert events[0]["context"]["conclusion"] == "failure" and events[0]["context"]["workflow"] == "CI"


# ------------------------------------------------------------ schedule CRUD


async def test_schedule_crud_and_validation():
    scripts = {"noop": lambda m, t: final("ok")}
    agents = [agent_spec("steady", "noop", max_cost=0.5)]
    async with Env("a-crud", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        auto = state.automations
        s = auto.create_schedule({"name": "Morning triage", "agent": "steady", "cron": "0 9 * * *", "timezone": "Asia/Shanghai", "prompt": "Triage the queue every morning.", "budget_usd": 0.2})
        check(s["enabled"] and s["agent_name"] == "steady" and s["timezone"] == "Asia/Shanghai", f"schedule payload {s}")
        check(s["next_run_at"].endswith("T01:00:00.000Z") or s["next_run_at"].endswith("T01:00:00.000Z"), f"next run {s['next_run_at']}")
        with pytest.raises(BadRequest):
            auto.create_schedule({"name": "Too rich", "agent": "steady", "cron": "* * * * *", "prompt": "This exceeds the charter cap.", "budget_usd": 5})
        with pytest.raises(BadRequest):
            auto.create_schedule({"name": "Bad", "agent": "steady", "cron": "nope", "prompt": "invalid cron expression here"})
        with pytest.raises(BadRequest):
            auto.create_schedule({"name": "Short", "agent": "steady", "cron": "* * * * *", "prompt": "tiny"})
        with pytest.raises(NotFound):
            auto.create_schedule({"name": "Ghost", "agent": "nobody", "cron": "* * * * *", "prompt": "agent does not exist"})
        u = auto.update_schedule(s["id"], {"enabled": False})
        check(u["enabled"] is False, "pause failed")
        u = auto.update_schedule(s["id"], {"enabled": True, "cron": "*/10 * * * *", "prompt": "Triage the queue every ten minutes."})
        check(u["enabled"] and u["cron"] == "*/10 * * * *" and u["next_run_at"] > s["created_at"] and u["next_run_at"] != s["next_run_at"], f"resume did not recompute next run: {u}")
        check(len(auto.list_schedules()) == 1, "list failed")
        auto.delete_schedule(s["id"])
        check(auto.list_schedules() == [], "delete failed")
        with pytest.raises(NotFound):
            auto.get_schedule(s["id"])
        check(state.service.audit_verify()["ok"], "audit broken")


# ------------------------------------------------------ schedule firing/idempotency


async def test_schedule_fires_once_and_advances_without_duplicates():
    def worker(messages, tools):
        return final("scheduled triage done")

    scripts = {"s-worker": worker}
    agents = [agent_spec("steady", "s-worker", max_cost=0.5)]
    async with Env("a-fire", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        auto = state.automations
        s = auto.create_schedule({"name": "Frequent triage", "agent": "steady", "cron": "* * * * *", "timezone": "UTC", "prompt": "Run the scheduled triage pass.", "budget_usd": 0.2})
        past = "2020-01-01T00:00:00.000Z"
        with state.db.write() as conn:
            conn.execute("UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, s["id"]))
        state.wake()
        # Wait for the run created from the schedule message.
        def fired_run():
            row = state.db.fetchone("SELECT * FROM runs WHERE goal = 'Run the scheduled triage pass.' ORDER BY created_at DESC LIMIT 1")
            return row

        row = await wait_until(fired_run, timeout=8, what="scheduled run created")
        d = await wait_run(state, row["id"], timeout=8)
        check(d["run"]["status"] == "completed", f"scheduled run {d['run']['status']}")
        msg = state.db.fetchone("SELECT * FROM messages WHERE origin = 'schedule' AND origin_ref = ?", (s["id"],))
        check(msg is not None and msg["occurrence_key"] == f"schedule:{s['id']}:{past}", f"schedule message {dict(msg) if msg else None}")
        check(msg["budget_cap_usd"] == 0.2, "schedule budget not recorded on message")

        def advanced():
            row = state.db.fetchone("SELECT next_run_at, last_message_id FROM schedules WHERE id = ?", (s["id"],))
            return row if row["next_run_at"] > "2020-01-02" else None

        srow = await wait_until(advanced, timeout=8, what="schedule advanced")
        check(srow["last_message_id"] == msg["id"], "last message not tracked")
        future_next = srow["next_run_at"]
        # Replaying the same persisted occurrence (simulated crash before commit of the advance)
        # must not create a second message.
        with state.db.write() as conn:
            conn.execute("UPDATE schedules SET next_run_at = ? WHERE id = ?", (past, s["id"]))
        fired = auto.fire_due_schedules(now="2099-01-01T00:00:00.000Z")
        check(fired == [], f"duplicate occurrence fired: {fired}")
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE origin = 'schedule' AND origin_ref = ?", (s["id"],))["n"] == 1, "schedule message duplicated")
        # Coalescing: the next occurrence is computed from now, not 2020 (single catch-up).
        new_next = state.db.fetchone("SELECT next_run_at FROM schedules WHERE id = ?", (s["id"],))["next_run_at"]
        check(new_next > future_next, f"next_run_at did not jump past now: {new_next}")
        # run-now creates a separate manual occurrence without moving next_run_at.
        now_out = auto.run_schedule_now(s["id"])
        check(now_out["message_id"] != msg["id"], "manual run reused message")
        check(state.service.audit_verify()["ok"], "audit broken")


# ---------------------------------------------------------------- webhooks


async def test_webhook_trigger_hmac_conditions_dedupe_and_oneshot():
    def noter(messages, tools):
        return final("webhook handled")

    scripts = {"w-agent": noter}
    agents = [agent_spec("oncall", "w-agent")]
    async with Env("a-hook", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        auto = state.automations
        trig = auto.create_trigger(
            {
                "name": "Deploy failure page",
                "agent": "oncall",
                "kind": "webhook",
                "config": {"conditions": [{"path": "action", "equals": "deploy_failed"}, {"path": "env", "in": ["prod", "staging"]}]},
                "prompt_template": "Deployment failed in {env} for {service}: run {run_url} ({payload})",
                "one_shot": True,
            }
        )
        tid = trig["id"]
        secret = trig["secret"]
        app = api_mod.create_app(state, manage_lifespan=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            auth = {"Authorization": f"Bearer {env.cfg.token}"}

            def post_hook(body: dict, *, sig: str | None, delivery: str = ""):
                raw = json.dumps(body).encode()
                headers = {"Content-Type": "application/json"}
                if sig is not None:
                    headers["X-Guildhouse-Signature"] = sig if sig != "VALID" else sign_body(secret, raw)
                if delivery:
                    headers["X-Guildhouse-Delivery"] = delivery
                return client.post(f"/api/v1/hooks/{tid}", content=raw, headers=headers)

            body = {"action": "deploy_failed", "env": "prod", "service": "billing", "run_url": "https://ci/run/9"}
            # unknown trigger
            r = await client.post("/api/v1/hooks/trg_missing", content=b"{}")
            check(r.status_code == 404, f"unknown hook → {r.status_code}")
            # bad / missing signatures
            check((await post_hook(body, sig=None)).status_code == 401, "missing signature accepted")
            check((await post_hook(body, sig="sha256=" + "0" * 64)).status_code == 401, "bad signature accepted")
            # valid signature, condition not matched
            r = await post_hook({"action": "deploy_started", "env": "prod"}, sig="VALID")
            check(r.status_code == 202 and r.json()["matched"] is False and r.json()["fired"] is False, f"unmatched: {r.status_code} {r.text}")
            # matched → fires once
            r = await post_hook(body, sig="VALID", delivery="delivery-1")
            check(r.status_code == 202, r.text)
            j = r.json()
            check(j["matched"] and j["fired"] and j["message_id"], f"webhook did not fire: {j}")
            msg_id = j["message_id"]
            # duplicate delivery id → duplicate, no new message
            r = await post_hook(body, sig="VALID", delivery="delivery-1")
            check(r.status_code == 202 and r.json()["fired"] is False and r.json()["duplicate"] is True, f"dedupe failed: {r.text}")
            check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE origin = 'trigger' AND origin_ref = ?", (tid,))["n"] == 1, "duplicate trigger message")
            # one-shot: disabled after first fire → next delivery refused
            r = await post_hook({**body, "run_url": "https://ci/run/10"}, sig="VALID", delivery="delivery-2")
            check(r.status_code == 409, f"one-shot trigger accepted a second event: {r.status_code}")
            # run dispatched & prompt rendered
            def got_msg():
                m = state.db.fetchone("SELECT run_id FROM messages WHERE id = ?", (msg_id,))
                return m if m and m["run_id"] else None

            m = await wait_until(got_msg, timeout=8, what="webhook message dispatched")
            d = await wait_run(state, m["run_id"], timeout=8)
            check(d["run"]["status"] == "completed", f"webhook run {d['run']['status']}")
            body_text = state.db.fetchone("SELECT body FROM messages WHERE id = ?", (msg_id,))["body"]
            check("Deployment failed in prod for billing: run https://ci/run/9" in body_text, f"prompt not rendered: {body_text[:200]}")
            check("{env}" not in body_text, "placeholder left unrendered")
            trig_after = auto.get_trigger(tid)
            check(trig_after["fire_count"] == 1 and trig_after["enabled"] is False and trig_after["last_fired_at"], f"trigger state {trig_after}")
            # oversized payload rejected
            big = b'{"x":"' + b"a" * (70 * 1024) + b'"}'
            r = await client.post(f"/api/v1/hooks/{tid}", content=big, headers={"X-Guildhouse-Signature": sign_body(secret, big)})
            check(r.status_code in (409, 413), f"oversized body → {r.status_code}")

            # invalid creation payloads
            r = await client.post("/api/v1/triggers", headers=auth, json={"name": "Bad repo", "agent": "oncall", "kind": "github_pull_request", "config": {"repo": "not-a-repo"}, "prompt_template": "x"})
            check(r.status_code == 400, f"bad repo → {r.status_code}")
            r = await client.post("/api/v1/triggers", headers=auth, json={"name": "Bad kind", "agent": "oncall", "kind": "nope", "prompt_template": "x"})
            check(r.status_code == 400, f"bad kind → {r.status_code}")
            # CRUD API
            r = await client.post("/api/v1/triggers", headers=auth, json={"name": "Manual hook", "agent": "oncall", "kind": "webhook", "config": {}, "prompt_template": "Hello {who}"})
            check(r.status_code == 201, r.text)
            t2 = r.json()
            check(t2["secret"] and t2["webhook_path"] == f"/api/v1/hooks/{t2['id']}", "trigger payload missing fields")
            r = await client.patch(f"/api/v1/triggers/{t2['id']}", headers=auth, json={"enabled": False})
            check(r.status_code == 200 and r.json()["enabled"] is False, "trigger disable failed")
            r = await client.get("/api/v1/triggers", headers=auth)
            check(r.status_code == 200 and len(r.json()["triggers"]) == 2, "trigger list failed")
            r = await client.delete(f"/api/v1/triggers/{t2['id']}", headers=auth)
            check(r.status_code == 200, "trigger delete failed")
        check(state.service.audit_verify()["ok"], "audit broken")


# ---------------------------------------------------------- github polling


async def test_github_pull_request_trigger_baselines_then_fires():
    def reviewer(messages, tools):
        return final("PR review queued")

    scripts = {"g-agent": reviewer}
    agents = [agent_spec("pr-reviewer", "g-agent")]
    box = {
        "pulls": [
            {
                "number": 1,
                "title": "Existing PR",
                "html_url": "https://github.com/acme/demo/pull/1",
                "updated_at": "2026-12-21T00:00:00Z",
                "base": {"ref": "main"},
                "head": {"ref": "feat-1"},
                "user": {"login": "alice"},
                "labels": [{"name": "review-me"}],
                "draft": False,
            }
        ],
        "requests": 0,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        box["requests"] += 1
        assert request.url.path == "/repos/acme/demo/pulls"
        return httpx.Response(200, json=box["pulls"])

    async with Env("a-gh", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        state.runtime.github_transport = httpx.MockTransport(handler)
        trig = state.automations.create_trigger(
            {
                "name": "PR needs review",
                "agent": "pr-reviewer",
                "kind": "github_pull_request",
                "config": {"repo": "acme/demo", "api_base": "https://fake.github", "interval_s": 1, "base_branch": "main", "label": "review-me"},
                "prompt_template": "Review PR #{number}: {title} by {author} ({head} -> {base}) {url}",
            }
        )
        tid = trig["id"]
        # First poll records a baseline and must NOT fire for the existing PR.
        await wait_until(lambda: "seen" in state.automations.get_trigger(tid)["state"], timeout=8, what="github baseline poll")
        t0 = state.automations.get_trigger(tid)
        check(t0["fire_count"] == 0 and t0["state"]["seen"].get("pull:1") == "2026-12-21T00:00:00Z", f"baseline wrong: {t0['state']}")
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE origin = 'trigger'")["n"] == 0, "baseline fired messages")
        # Now the PR gets a new commit and a second PR appears.
        box["pulls"] = [
            {**box["pulls"][0], "updated_at": "2026-12-21T01:00:00Z"},
            {
                "number": 2,
                "title": "New bugfix",
                "html_url": "https://github.com/acme/demo/pull/2",
                "updated_at": "2026-12-21T01:00:00Z",
                "base": {"ref": "main"},
                "head": {"ref": "fix-2"},
                "user": {"login": "bob"},
                "labels": [{"name": "review-me"}],
                "draft": False,
            },
        ]
        await wait_until(lambda: state.automations.get_trigger(tid)["fire_count"] == 2, timeout=10, what="github trigger fires for new/updated PRs")
        msgs = state.db.fetchall("SELECT * FROM messages WHERE origin = 'trigger' AND origin_ref = ? ORDER BY created_at ASC", (tid,))
        check(len(msgs) == 2, f"expected 2 trigger messages, got {len(msgs)}")
        bodies = "\n".join(m["body"] for m in msgs)
        check("Review PR #1: Existing PR by alice (feat-1 -> main)" in bodies, f"PR #1 prompt wrong: {bodies[:300]}")
        check("Review PR #2: New bugfix by bob (fix-2 -> main)" in bodies, "PR #2 prompt missing")
        # Both triggered runs complete.
        for m in msgs:
            def dispatched(msg_id=m["id"]):
                return state.db.fetchone("SELECT run_id FROM messages WHERE id = ?", (msg_id,))["run_id"]

            run_id = await wait_until(dispatched, timeout=8, what="trigger message dispatched")
            d = await wait_run(state, run_id, timeout=8)
            check(d["run"]["status"] == "completed", f"triggered run {d['run']['status']}")
        # Another poll cycle with unchanged PRs must not fire again.
        before = box["requests"]
        await wait_until(lambda: box["requests"] >= before + 1, timeout=6, what="next github poll")
        await asyncio.sleep(0.3)
        final_trig = state.automations.get_trigger(tid)
        check(final_trig["fire_count"] == 2, f"unchanged PRs fired again: {final_trig['fire_count']}")
        check(state.service.audit_verify()["ok"], "audit broken")


async def test_webhook_disabled_and_auth_error_types():
    async with Env("a-auth", {"noop": lambda m, t: final("ok")}, [agent_spec("oncall", "noop")], BASE_FILES) as env:
        state = env.state
        assert state is not None
        t = state.automations.create_trigger({"name": "Hook", "agent": "oncall", "kind": "webhook", "config": {}, "prompt_template": "Hi {x}"})
        with pytest.raises(WebhookAuthError):
            state.automations.handle_webhook(t["id"], b'{"x": 1}', "sha256=deadbeef", None)
        state.automations.update_trigger(t["id"], {"enabled": False})
        with pytest.raises(Conflict):
            state.automations.handle_webhook(t["id"], b'{"x": 1}', sign_body(t["secret"], b'{"x": 1}'), None)
        with pytest.raises(NotFound):
            state.automations.handle_webhook("trg_missing", b"{}", "sha256=x", None)
