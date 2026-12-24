"""Tests for scoped gateway API keys: auth boundary, agent allowlists, budget and wait ceilings, thread namespaces."""

from __future__ import annotations

import time

import httpx

from guildhouse import api as api_mod
from guildhouse.prove import BASE_FILES, Env, agent_spec, call, check, final, turns, wait_run


def _answer(text: str):
    def script(messages, tools):
        return final(text)

    return script


async def test_gateway_keys_crud_and_auth_boundaries():
    scripts = {"gw-keys": _answer("Scoped key answer.")}
    agents = [agent_spec("scout", "gw-keys"), agent_spec("other", "gw-keys")]
    async with Env("gk1", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        app = api_mod.create_app(state, manage_lifespan=False)
        owner = {"Authorization": f"Bearer {env.cfg.token}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # create a scoped key (owner token only)
            r = await client.post(
                "/api/v1/gateway/keys",
                headers=owner,
                json={"name": "release-bot", "allowed_agents": ["scout"], "max_budget_usd": 0.5, "max_wait_s": 30},
            )
            check(r.status_code == 201, r.text)
            created = r.json()
            key_id, secret = created["id"], created["key"]
            check(key_id.startswith("gky_") and secret.startswith("ghk_") and len(secret) >= 32, created)
            check(created["key_prefix"] == secret[:12] and created["allowed_agents"] == ["scout"], created)
            check(created["max_budget_usd"] == 0.5 and created["max_wait_s"] == 30 and created["enabled"] is True, created)
            check(created["last_used_at"] is None, created)

            # list never returns the secret or hash
            r = await client.get("/api/v1/gateway/keys", headers=owner)
            listed = r.json()["keys"]
            check(len(listed) == 1 and listed[0]["id"] == key_id, listed)
            check("key" not in listed[0] and "key_hash" not in listed[0] and secret not in r.text, listed[0])

            # validation
            dup = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "release-bot"})
            check(dup.status_code == 409, dup.status_code)
            for body, status in [
                ({"name": "X"}, 400),
                ({"name": "ok-name", "allowed_agents": ["ghost"]}, 404),
                ({"name": "ok-name", "max_wait_s": 601}, 400),
                ({"name": "ok-name", "max_budget_usd": -1}, 400),
                ({"name": "ok-name", "max_budget_usd": True}, 400),
                ({"name": "ok-name", "allowed_agents": "scout"}, 400),
            ]:
                rr = await client.post("/api/v1/gateway/keys", headers=owner, json=body)
                check(rr.status_code == status, f"{body} → {rr.status_code} {rr.text[:160]}")
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={})
            check(rr.status_code == 400, rr.status_code)
            rr = await client.patch("/api/v1/gateway/keys/gky_missing", headers=owner, json={"enabled": False})
            check(rr.status_code == 404, rr.status_code)

            # gateway keys are rejected on the admin API, in both header styles
            for headers in ({"x-api-key": secret}, {"Authorization": f"Bearer {secret}"}):
                rr = await client.get("/api/v1/agents", headers=headers)
                check(rr.status_code == 401, f"key on /api/v1 → {rr.status_code}")
            rr = await client.post("/api/v1/gateway/keys", headers={"x-api-key": secret}, json={"name": "nope"})
            check(rr.status_code == 401, rr.status_code)

            # /v1/models is filtered by allowed agents for scoped keys
            r = await client.get("/v1/models", headers={"x-api-key": secret})
            ids = [m["id"] for m in r.json()["data"]]
            check(ids == ["agent:scout"], f"scoped models {ids}")
            r = await client.get("/v1/models", headers=owner)
            check([m["id"] for m in r.json()["data"]] == ["agent:other", "agent:scout"], r.text)
            rr = await client.get("/v1/models", headers={"x-api-key": "ghk_not-a-real-key"})
            check(rr.status_code == 401 and rr.json()["error"]["type"] == "authentication_error", rr.text)

            # scoped key calls its allowed agent; the verified key name overrides a spoofed caller label
            r = await client.post(
                "/v1/messages",
                headers={"x-api-key": secret, "x-guildhouse-caller": "spoofed-caller", "x-guildhouse-thread": "t-1"},
                json={"model": "agent:scout", "messages": [{"role": "user", "content": "Answer with the scoped key please."}]},
            )
            check(r.status_code == 200 and r.json()["content"][0]["text"] == "Scoped key answer.", r.text)
            run_id = r.headers["x-guildhouse-run-id"]
            msg = state.db.fetchone("SELECT * FROM messages WHERE run_id = ?", (run_id,))
            check(msg["subject"] == "Gateway · release-bot" and msg["origin_ref"] == "release-bot:t-1", dict(msg))
            created_audit = state.db.fetchall("SELECT * FROM audit_log WHERE subject_id = ? ORDER BY seq", (run_id,))
            check(any(a["action"] == "run.created" and a["actor"] == "gateway:release-bot" for a in created_audit), [dict(a) for a in created_audit])
            msg_audit = state.db.fetchone("SELECT * FROM audit_log WHERE action = 'message.created' AND subject_id = ?", (msg["id"],))
            check(msg_audit["actor"] == "gateway:release-bot", dict(msg_audit))
            check(state.gateway_keys.list_keys()[0]["last_used_at"] is not None, "last_used_at not updated")

            # snapshot endpoint respects the allowlist
            rr = await client.get(f"/v1/gateway/runs/{run_id}", headers={"x-api-key": secret})
            check(rr.status_code == 200 and rr.json()["agent"] == "scout", rr.text)

            # another agent is forbidden for this key (no run created), but visible to the owner
            before = state.db.fetchone("SELECT COUNT(*) AS n FROM runs")["n"]
            rr = await client.post(
                "/v1/messages",
                headers={"x-api-key": secret},
                json={"model": "agent:other", "messages": [{"role": "user", "content": "Try to reach the other agent."}]},
            )
            check(rr.status_code == 403 and rr.json()["error"]["type"] == "permission_error", rr.text)
            check("not allowed to call agent" in rr.json()["error"]["message"], rr.text)
            check(state.db.fetchone("SELECT COUNT(*) AS n FROM runs")["n"] == before, "forbidden call created a run")
            rr = await client.post("/v1/messages", headers=owner, json={"model": "agent:other", "messages": [{"role": "user", "content": "Owner calls the other agent."}]})
            check(rr.status_code == 200, rr.text)
            other_run = rr.headers["x-guildhouse-run-id"]
            rr = await client.get(f"/v1/gateway/runs/{other_run}", headers={"x-api-key": secret})
            check(rr.status_code == 403 and rr.json()["error"]["type"] == "permission_error", rr.text)
            rr = await client.get(f"/v1/gateway/runs/{other_run}", headers=owner)
            check(rr.status_code == 200, rr.text)

            # pause → 401; resume → works; delete → 401 and gone
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"enabled": False})
            check(rr.status_code == 200 and rr.json()["enabled"] is False, rr.text)
            rr = await client.get("/v1/models", headers={"x-api-key": secret})
            check(rr.status_code == 401, f"paused key → {rr.status_code}")
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"enabled": True, "allowed_agents": ["scout", "other"]})
            check(rr.status_code == 200 and sorted(rr.json()["allowed_agents"]) == ["other", "scout"], rr.text)
            rr = await client.post("/v1/messages", headers={"x-api-key": secret}, json={"model": "agent:other", "messages": [{"role": "user", "content": "Now allowed to call the other agent."}]})
            check(rr.status_code == 200, rr.text)
            rr = await client.delete(f"/api/v1/gateway/keys/{key_id}", headers=owner)
            check(rr.status_code == 200 and rr.json()["removed"] == key_id, rr.text)
            rr = await client.get("/v1/models", headers={"x-api-key": secret})
            check(rr.status_code == 401, f"deleted key → {rr.status_code}")
            rr = await client.delete(f"/api/v1/gateway/keys/{key_id}", headers=owner)
            check(rr.status_code == 404, rr.status_code)
            check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_gateway_key_limits_and_thread_namespaces():
    seen: list[str] = []

    def scout(messages, tools):
        seen.append(str(messages[-1].get("content") or ""))
        return final("Gateway scoped answer.")

    def reader(messages, tools):
        if turns(messages) == 0:
            return call("read_file", {"path": "secrets/prod.env"})
        return final("Reader done after approval.")

    scripts = {"gw-limits": scout, "gw-reader": reader}
    agents = [agent_spec("scout", "gw-limits"), agent_spec("reader", "gw-reader", tools=["read_file"])]
    async with Env("gk2", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        app = api_mod.create_app(state, manage_lifespan=False)
        owner = {"Authorization": f"Bearer {env.cfg.token}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            key_a = (
                await client.post(
                    "/api/v1/gateway/keys",
                    headers=owner,
                    json={"name": "team-a", "allowed_agents": ["scout", "reader"], "max_budget_usd": 0.2, "max_wait_s": 0.6},
                )
            ).json()["key"]
            key_b = (await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "team-b", "allowed_agents": ["scout"]})).json()["key"]
            ha, hb = {"x-api-key": key_a}, {"x-api-key": key_b}

            # per-call budget defaults to the key ceiling
            r = await client.post("/v1/messages", headers={**ha, "x-guildhouse-thread": "budget-1"}, json={"model": "agent:scout", "messages": [{"role": "user", "content": "Call under the key budget ceiling."}]})
            check(r.status_code == 200, r.text)
            session = state.db.fetchone("SELECT s.budget_cap_usd FROM runs r JOIN sessions s ON s.id = r.session_id WHERE r.id = ?", (r.headers["x-guildhouse-run-id"],))
            check(abs(float(session["budget_cap_usd"]) - 0.2) < 1e-9, dict(session))

            # an explicit smaller budget is honoured; a larger one is rejected in both API shapes
            r = await client.post("/v1/messages", headers=ha, json={"model": "agent:scout", "messages": [{"role": "user", "content": "Use a smaller explicit budget."}], "metadata": {"guildhouse": {"budget_usd": 0.1}}})
            check(r.status_code == 200, r.text)
            session = state.db.fetchone("SELECT s.budget_cap_usd FROM runs r JOIN sessions s ON s.id = r.session_id WHERE r.id = ?", (r.headers["x-guildhouse-run-id"],))
            check(abs(float(session["budget_cap_usd"]) - 0.1) < 1e-9, dict(session))
            r = await client.post("/v1/messages", headers=ha, json={"model": "agent:scout", "messages": [{"role": "user", "content": "Try to ask for a bigger budget."}], "metadata": {"guildhouse": {"budget_usd": 0.5}}})
            check(r.status_code == 403 and r.json()["error"]["type"] == "permission_error" and "max_budget_usd" in r.text, r.text)
            r = await client.post("/v1/chat/completions", headers=ha, json={"model": "agent:scout", "messages": [{"role": "user", "content": "Try to ask for a bigger budget."}], "metadata": {"guildhouse": {"budget_usd": 0.5}}})
            check(r.status_code == 403 and r.json()["error"]["code"] == "permission_error" and "max_budget_usd" in r.text, r.text)

            # the wait ceiling clamps even an explicit large wait_seconds (approval-gated run returns 409 quickly)
            started = time.monotonic()
            r = await client.post(
                "/v1/messages",
                headers=ha,
                json={
                    "model": "agent:reader",
                    "messages": [{"role": "user", "content": "Inspect the sensitive env file for key names."}],
                    "metadata": {"guildhouse": {"wait_seconds": 60}},
                },
            )
            elapsed = time.monotonic() - started
            check(r.status_code == 409 and r.json()["error"]["type"] == "guildhouse_waiting_approval", r.text[:200])
            check(elapsed < 5.0, f"wait cap was not applied (elapsed {elapsed:.2f}s)")
            for approval in state.service.list_approvals(status="pending"):
                state.service.decide_approval(approval["id"], "approve", reason="key limits test", decided_by="owner")
            state.runtime.wake()
            check((await wait_run(state, r.json()["error"]["run_id"]))["run"]["status"] == "completed", "approved run did not finish")

            # thread memory is namespaced per gateway key: team-a and team-b do not share memory on the same thread id
            r = await client.post(
                "/v1/messages",
                headers={**ha, "x-guildhouse-thread": "shared"},
                json={"model": "agent:scout", "messages": [{"role": "user", "content": "My code word is FALCON, remember it."}]},
            )
            check(r.status_code == 200 and r.headers.get("x-guildhouse-thread") == "shared", r.text)
            msg_a = state.db.fetchone("SELECT * FROM messages WHERE run_id = ?", (r.headers["x-guildhouse-run-id"],))
            check(msg_a["origin_ref"] == "team-a:shared", dict(msg_a))
            r = await client.post(
                "/v1/messages",
                headers={**ha, "x-guildhouse-thread": "shared"},
                json={"model": "agent:scout", "messages": [{"role": "user", "content": "What did I ask you to remember?"}]},
            )
            check(r.status_code == 200, r.text)
            check("Earlier in this gateway thread" in seen[-1] and "FALCON" in seen[-1], seen[-1][:400])
            r = await client.post(
                "/v1/messages",
                headers={**hb, "x-guildhouse-thread": "shared"},
                json={"model": "agent:scout", "messages": [{"role": "user", "content": "What did I ask you to remember?"}]},
            )
            check(r.status_code == 200, r.text)
            check("Earlier in this gateway thread" not in seen[-1] and "FALCON" not in seen[-1], seen[-1][:400])
            msg_b = state.db.fetchone("SELECT * FROM messages WHERE run_id = ?", (r.headers["x-guildhouse-run-id"],))
            check(msg_b["origin_ref"] == "team-b:shared" and msg_b["subject"] == "Gateway · team-b", dict(msg_b))
            # the owner token keeps its own (un-namespaced) thread namespace
            r = await client.post(
                "/v1/messages",
                headers={**owner, "x-guildhouse-thread": "shared"},
                json={"model": "agent:scout", "messages": [{"role": "user", "content": "Owner asks the same thread question."}]},
            )
            check(r.status_code == 200, r.text)
            check("Earlier in this gateway thread" not in seen[-1], seen[-1][:300])
            msg_o = state.db.fetchone("SELECT * FROM messages WHERE run_id = ?", (r.headers["x-guildhouse-run-id"],))
            check(msg_o["origin_ref"] == "shared", dict(msg_o))
            check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_gateway_key_rate_limit_and_calls_total():
    scripts = {"gw-rl": _answer("Rate limited answer.")}
    agents = [agent_spec("scout", "gw-rl")]
    async with Env("gk3", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        app = api_mod.create_app(state, manage_lifespan=False)
        owner = {"Authorization": f"Bearer {env.cfg.token}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for bad in (0, 601, True, 1.5, "fast"):
                rr = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "rl-bad", "rate_limit_rpm": bad})
                check(rr.status_code == 400, f"rate_limit_rpm {bad!r} → {rr.status_code}")
            r = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "limited", "allowed_agents": ["scout"], "rate_limit_rpm": 2})
            check(r.status_code == 201, r.text)
            created = r.json()
            key_id, secret = created["id"], created["key"]
            check(created["rate_limit_rpm"] == 2 and created["calls_total"] == 0, created)
            hdr = {"x-api-key": secret}
            msg = {"model": "agent:scout", "messages": [{"role": "user", "content": "Answer within the rate limit please."}]}
            for i in range(2):
                rr = await client.post("/v1/messages", headers=hdr, json=msg)
                check(rr.status_code == 200, f"call {i} → {rr.status_code} {rr.text[:160]}")
            listed = (await client.get("/api/v1/gateway/keys", headers=owner)).json()["keys"][0]
            check(listed["calls_total"] == 2 and listed["rate_limit_rpm"] == 2, listed)

            # the third call inside the minute is rejected in both API shapes and creates no run
            before = state.db.fetchone("SELECT COUNT(*) AS n FROM runs")["n"]
            rr = await client.post("/v1/messages", headers=hdr, json=msg)
            check(rr.status_code == 429 and rr.json()["error"]["type"] == "rate_limit_error", rr.text)
            retry_after = int(rr.headers.get("retry-after", "0"))
            check("rate limit" in rr.json()["error"]["message"] and 1 <= retry_after <= 60, (rr.text[:200], rr.headers.get("retry-after")))
            check(state.db.fetchone("SELECT COUNT(*) AS n FROM runs")["n"] == before, "rate-limited call created a run")
            rr = await client.post("/v1/chat/completions", headers=hdr, json=msg)
            check(rr.status_code == 429 and rr.json()["error"]["code"] == "rate_limit_error" and 1 <= int(rr.headers.get("retry-after", "0")) <= 60, rr.text)
            # non-model routes are not counted or limited; the owner token is unaffected
            rr = await client.get("/v1/models", headers=hdr)
            check(rr.status_code == 200, rr.text)
            rr = await client.post("/v1/messages", headers=owner, json=msg)
            check(rr.status_code == 200, rr.text)
            listed = (await client.get("/api/v1/gateway/keys", headers=owner)).json()["keys"][0]
            check(listed["calls_total"] == 2, listed)

            # raising the limit allows calls again; null clears the ceiling
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"rate_limit_rpm": 10})
            check(rr.status_code == 200 and rr.json()["rate_limit_rpm"] == 10, rr.text)
            rr = await client.post("/v1/messages", headers=hdr, json=msg)
            check(rr.status_code == 200, rr.text)
            listed = (await client.get("/api/v1/gateway/keys", headers=owner)).json()["keys"][0]
            check(listed["calls_total"] == 3, listed)
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"rate_limit_rpm": None})
            check(rr.status_code == 200 and rr.json()["rate_limit_rpm"] is None, rr.text)
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"rate_limit_rpm": 0})
            check(rr.status_code == 400, rr.text)
            check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_gateway_call_log_and_spend():
    scripts = {"gw-calls": _answer("Call logged.")}
    agents = [agent_spec("scout", "gw-calls"), agent_spec("other", "gw-calls")]
    async with Env("gk4", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        app = api_mod.create_app(state, manage_lifespan=False)
        owner = {"Authorization": f"Bearer {env.cfg.token}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "analytics", "allowed_agents": ["scout"]})
            check(r.status_code == 201 and r.json()["spend_usd"] == 0.0, r.text)
            key_id, secret = r.json()["id"], r.json()["key"]
            hdr = {"x-api-key": secret}

            r = await client.post("/v1/messages", headers=hdr, json={"model": "agent:scout", "messages": [{"role": "user", "content": "First call through the analytics key."}]})
            check(r.status_code == 200, r.text)
            run_a = r.headers["x-guildhouse-run-id"]
            r = await client.post(
                "/v1/messages",
                headers={**owner, "x-guildhouse-caller": "owner-cli"},
                json={"model": "agent:scout", "messages": [{"role": "user", "content": "Second call from the owner CLI."}]},
            )
            check(r.status_code == 200, r.text)
            run_o = r.headers["x-guildhouse-run-id"]

            # forbidden and invalid calls are never logged
            rr = await client.post("/v1/messages", headers=hdr, json={"model": "agent:other", "messages": [{"role": "user", "content": "Forbidden call must not be logged."}]})
            check(rr.status_code == 403, rr.status_code)
            rr = await client.post("/v1/messages", headers=hdr, json={"model": "agent:scout", "messages": [{"role": "user", "content": "x"}]})
            check(rr.status_code == 400, rr.status_code)

            calls = (await client.get("/api/v1/gateway/calls", headers=owner)).json()["calls"]
            check(len(calls) == 2, calls)
            newest, oldest = calls
            check(newest["run_id"] == run_o and newest["key_id"] is None and newest["key_name"] is None and newest["caller"] == "owner-cli", newest)
            check(oldest["run_id"] == run_a and oldest["key_id"] == key_id and oldest["key_name"] == "analytics" and oldest["caller"] == "analytics", oldest)
            check(oldest["agent"] == "scout" and oldest["run_status"] == "completed" and oldest["cost_usd"] > 0, oldest)

            # per-key spend equals the tree cost of its calls; calls_total counts submissions
            keys = (await client.get("/api/v1/gateway/keys", headers=owner)).json()["keys"]
            k = keys[0]
            check(k["calls_total"] == 1 and abs(k["spend_usd"] - oldest["cost_usd"]) < 1e-9, k)

            # filter by key name or id; unknown filter is empty
            f1 = (await client.get("/api/v1/gateway/calls", headers=owner, params={"key": "analytics"})).json()["calls"]
            f2 = (await client.get("/api/v1/gateway/calls", headers=owner, params={"key": key_id})).json()["calls"]
            f3 = (await client.get("/api/v1/gateway/calls", headers=owner, params={"key": "nope"})).json()["calls"]
            check([c["run_id"] for c in f1] == [run_a] and [c["run_id"] for c in f2] == [run_a] and f3 == [], (f1, f2, f3))
            rr = await client.get("/api/v1/gateway/calls", headers=hdr)
            check(rr.status_code == 401, rr.status_code)

            # deleting the key keeps history with the key-name snapshot (key_id becomes null)
            rr = await client.delete(f"/api/v1/gateway/keys/{key_id}", headers=owner)
            check(rr.status_code == 200, rr.text)
            history = (await client.get("/api/v1/gateway/calls", headers=owner, params={"key": "analytics"})).json()["calls"]
            check(len(history) == 1 and history[0]["key_id"] is None and history[0]["key_name"] == "analytics" and history[0]["run_id"] == run_a, history)
            check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_gateway_key_cumulative_spend_limit():
    scripts = {"gw-spend": _answer("Spend-capped answer.")}
    agents = [agent_spec("scout", "gw-spend")]
    async with Env("gk5", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        app = api_mod.create_app(state, manage_lifespan=False)
        owner = {"Authorization": f"Bearer {env.cfg.token}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for bad in (0, -1, True, "lots"):
                rr = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "s-bad", "max_spend_usd": bad})
                check(rr.status_code == 400, f"max_spend {bad!r} → {rr.status_code}")
            r = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "capped", "allowed_agents": ["scout"]})
            check(r.status_code == 201 and r.json()["max_spend_usd"] is None, r.text)
            key_id, secret = r.json()["id"], r.json()["key"]
            hdr = {"x-api-key": secret}
            msg = {"model": "agent:scout", "messages": [{"role": "user", "content": "Answer once so spend is recorded."}]}

            rr = await client.post("/v1/messages", headers=hdr, json=msg)
            check(rr.status_code == 200, rr.text)
            calls = (await client.get("/api/v1/gateway/calls", headers=owner, params={"key": "capped"})).json()["calls"]
            s1 = calls[0]["cost_usd"]
            check(s1 > 0, calls)

            # a cumulative allowance below the charter cap: the next call is clamped to the remaining allowance
            cap = round(s1 * 4 + 0.5, 6)
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"max_spend_usd": cap})
            check(rr.status_code == 200 and rr.json()["max_spend_usd"] == cap and abs(rr.json()["spend_usd"] - s1) < 1e-9, rr.text)
            rr = await client.post("/v1/messages", headers=hdr, json=msg)
            check(rr.status_code == 200, rr.text)
            run_id = rr.headers["x-guildhouse-run-id"]
            session = state.db.fetchone("SELECT s.budget_cap_usd FROM runs r JOIN sessions s ON s.id = r.session_id WHERE r.id = ?", (run_id,))
            remaining = cap - s1
            check(abs(float(session["budget_cap_usd"]) - remaining) < 1e-5, (dict(session), remaining))
            listed = (await client.get("/api/v1/gateway/keys", headers=owner)).json()["keys"][0]
            spent = listed["spend_usd"]
            check(spent > s1 and listed["calls_total"] == 2 and listed["max_spend_usd"] == cap, listed)

            # lowering the ceiling below the current spend rejects new calls before any run or log row is created
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"max_spend_usd": round(spent * 0.99, 6)})
            check(rr.status_code == 200, rr.text)
            before_runs = state.db.fetchone("SELECT COUNT(*) AS n FROM runs")["n"]
            before_calls = state.db.fetchone("SELECT COUNT(*) AS n FROM gateway_calls")["n"]
            rr = await client.post("/v1/messages", headers=hdr, json=msg)
            check(rr.status_code == 403 and rr.json()["error"]["type"] == "permission_error" and "cumulative spend limit" in rr.text, rr.text)
            rr = await client.post("/v1/chat/completions", headers=hdr, json=msg)
            check(rr.status_code == 403 and rr.json()["error"]["code"] == "permission_error" and "cumulative spend limit" in rr.text, rr.text)
            check(state.db.fetchone("SELECT COUNT(*) AS n FROM runs")["n"] == before_runs, "spend-capped call created a run")
            check(state.db.fetchone("SELECT COUNT(*) AS n FROM gateway_calls")["n"] == before_calls, "spend-capped call was logged")

            # the owner token is unaffected; clearing the ceiling re-enables the key
            rr = await client.post("/v1/messages", headers=owner, json=msg)
            check(rr.status_code == 200, rr.text)
            rr = await client.patch(f"/api/v1/gateway/keys/{key_id}", headers=owner, json={"max_spend_usd": None})
            check(rr.status_code == 200 and rr.json()["max_spend_usd"] is None, rr.text)
            rr = await client.post("/v1/messages", headers=hdr, json=msg)
            check(rr.status_code == 200, rr.text)
            check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_gateway_key_budget_ceiling_clamped_to_charter():
    scripts = {"gw-clamp": _answer("Clamped answer.")}
    agents = [agent_spec("scout", "gw-clamp", max_cost=0.2)]
    async with Env("gk6", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        app = api_mod.create_app(state, manage_lifespan=False)
        owner = {"Authorization": f"Bearer {env.cfg.token}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post("/api/v1/gateway/keys", headers=owner, json={"name": "ceil", "allowed_agents": ["scout"], "max_budget_usd": 0.25})
            check(r.status_code == 201, r.text)
            secret = r.json()["key"]
            hdr = {"x-api-key": secret}
            msg = {"model": "agent:scout", "messages": [{"role": "user", "content": "Call under the key ceiling above the charter cap."}]}
            # the key ceiling (0.25) is above the charter cap (0.2): default budget clamps to the charter cap
            r = await client.post("/v1/messages", headers=hdr, json=msg)
            check(r.status_code == 200, r.text)
            session = state.db.fetchone("SELECT s.budget_cap_usd FROM runs r JOIN sessions s ON s.id = r.session_id WHERE r.id = ?", (r.headers["x-guildhouse-run-id"],))
            check(abs(float(session["budget_cap_usd"]) - 0.2) < 1e-9, dict(session))
            # a smaller explicit budget still wins; above the key ceiling is forbidden
            r = await client.post("/v1/messages", headers=hdr, json={**msg, "metadata": {"guildhouse": {"budget_usd": 0.15}}})
            check(r.status_code == 200, r.text)
            session = state.db.fetchone("SELECT s.budget_cap_usd FROM runs r JOIN sessions s ON s.id = r.session_id WHERE r.id = ?", (r.headers["x-guildhouse-run-id"],))
            check(abs(float(session["budget_cap_usd"]) - 0.15) < 1e-9, dict(session))
            r = await client.post("/v1/messages", headers=hdr, json={**msg, "metadata": {"guildhouse": {"budget_usd": 0.3}}})
            check(r.status_code == 403 and r.json()["error"]["type"] == "permission_error", r.text)
            check(state.service.audit_verify()["ok"], "audit chain broken")
