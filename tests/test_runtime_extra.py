from __future__ import annotations

import asyncio

import pytest

from guildhouse.prove import (
    BASE_FILES,
    Env,
    agent_spec,
    brief,
    call,
    calls,
    check,
    final,
    joined,
    model_requests,
    tool_messages,
    turns,
    wait_run,
    wait_until,
)
from guildhouse.service import Conflict


async def test_failed_child_is_a_result_not_an_abort():
    def lead(messages, tools):
        if turns(messages) == 0:
            return calls(
                ("delegate", {"role": "good-child", "brief": brief("Return a short confirmation", ["src"])}),
                ("delegate", {"role": "bad-child", "brief": brief("This child's provider script is missing", ["src"])}),
            )
        return final("lead survived a failed child")

    scripts = {"x-lead": lead, "x-good": lambda m, t: final("good child ok")}
    # bad-child references mock/x-missing which is intentionally unregistered -> provider_error
    agents = [
        agent_spec("lead", "x-lead", roles=["good-child", "bad-child"]),
        agent_spec("good-child", "x-good"),
        agent_spec("bad-child", "x-missing"),
    ]
    async with Env("x1", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("lead", "Delegate to one healthy child and one broken child.")
        state.wake()
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "completed", f"lead status {d['run']['status']}")
        by = {r["agent_name"]: r for r in d["tree"]}
        check(by["good-child"]["status"] == "completed", "good child failed")
        check(by["bad-child"]["status"] == "failed" and by["bad-child"]["termination_reason"] == "provider_error", f"bad child {by['bad-child']['status']}/{by['bad-child']['termination_reason']}")
        completions = [e for e in d["events"] if e["type"] == "delegation.completed"]
        statuses = {e["payload"]["role"]: e["payload"]["status"] for e in completions}
        check(statuses == {"good-child": "completed", "bad-child": "failed"}, f"delegation events {statuses}")
        lead_last = model_requests(state, "x-lead")[-1]["messages"]
        outs = tool_messages(lead_last)
        check(len(outs) == 2, f"expected 2 child tool results, got {len(outs)}")
        check(outs[0]["is_error"] is False and outs[1]["is_error"] is True, "tool error flags wrong")
        check('"status": "failed"' in outs[1]["content"], "failed child report missing status")
        check(d["run"]["cost_usd"] > 0 and d["session"]["budget"]["reserved_usd"] == 0, "budget not settled")


async def test_send_message_queues_durable_agent_to_agent_work():
    def talker(messages, tools):
        if turns(messages) == 0:
            return call("send_message", {"to": "listener", "subject": "ping", "body": "hello LISTENER_MARKER_42"})
        return final("message queued")

    scripts = {"x-talker": talker, "x-listener": lambda m, t: final("listener received it")}
    agents = [agent_spec("talker", "x-talker", tools=["send_message"], allow=["listener"]), agent_spec("listener", "x-listener")]
    async with Env("x2", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("talker", "Send a durable message to the listener agent and finish.")
        state.wake()
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "completed", f"talker status {d['run']['status']}")
        check(any(e["type"] == "message.sent" for e in d["events"]), "message.sent event missing")
        msg = state.db.fetchone("SELECT * FROM messages WHERE body = 'hello LISTENER_MARKER_42'")
        check(msg is not None and msg["sender_kind"] == "agent", "agent message not stored")
        await wait_until(
            lambda: (m := state.db.fetchone("SELECT * FROM messages WHERE id = ?", (msg["id"],))) and m["status"] == "answered" and m["run_id"],
            what="listener dispatched and answered the message",
        )
        listener_run_id = state.db.fetchone("SELECT run_id FROM messages WHERE id = ?", (msg["id"],))["run_id"]
        ld = state.service.get_run(listener_run_id)
        check(ld["run"]["status"] == "completed" and ld["run"]["agent_name"] == "listener", "listener run did not complete")
        replies = state.db.fetchall("SELECT * FROM messages WHERE reply_to = ?", (msg["id"],))
        check(len(replies) == 1 and replies[0]["sender_kind"] == "agent" and "listener received it" in replies[0]["body"], "reply message missing")
        check(len(state.service.search("LISTENER_MARKER_42")) >= 1, "message body not searchable")
        check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_send_message_allowlist_is_enforced():
    def talker(messages, tools):
        if turns(messages) == 0:
            return calls(
                ("send_message", {"to": "boss", "body": "not allowed to message the boss"}),
                ("send_message", {"to": "listener", "body": "allowed message"}),
            )
        return final("done")

    scripts = {"x-talker": talker, "x-listener": lambda m, t: final("ok")}
    agents = [agent_spec("talker", "x-talker", tools=["send_message"], allow=["listener"]), agent_spec("listener", "x-listener"), agent_spec("boss", "x-listener")]
    async with Env("x3", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("talker", "Try to message an agent outside the allowlist.")
        state.wake()
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "completed", "talker failed")
        denied = [e for e in d["events"] if e["type"] == "policy.denied"]
        check(len(denied) == 1 and "not in this agent's messaging allowlist" in denied[0]["payload"]["reason"], f"denials {denied}")
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE body = 'not allowed to message the boss'")["n"] == 0, "disallowed message was stored")
        await wait_until(lambda: state.db.fetchone("SELECT status FROM messages WHERE body = 'allowed message'")["status"] == "answered", what="allowed message answered")


async def test_dispatch_limit_per_run():
    def lead(messages, tools):
        if turns(messages) == 0:
            return calls(
                ("delegate", {"role": "worker-one", "brief": brief("First child task for dispatch limit", ["src"])}),
                ("delegate", {"role": "worker-two", "brief": brief("Second child task for dispatch limit", ["src"])}),
                ("delegate", {"role": "worker-one", "brief": brief("Third child must be refused by the limit", ["src"])}),
            )
        return final("done with two children")

    scripts = {"x-lead": lead, "x-w1": lambda m, t: final("w1"), "x-w2": lambda m, t: final("w2")}
    agents = [
        agent_spec("lead", "x-lead", roles=["worker-one", "worker-two"], max_dispatches=2),
        agent_spec("worker-one", "x-w1"),
        agent_spec("worker-two", "x-w2"),
    ]
    async with Env("x4", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("lead", "Attempt three delegations when the run allows only two.")
        state.wake()
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "completed", "lead failed")
        children = [r for r in d["tree"] if r["depth"] == 1]
        check(len(children) == 2, f"expected 2 children, got {len(children)}")
        denied = " | ".join(str(e["payload"].get("reason", "")) for e in d["events"] if e["type"] == "policy.denied")
        check("dispatch limit reached" in denied, f"limit denial missing: {denied}")


async def test_provider_error_finalises_without_charge():
    agents = [agent_spec("broke", "x-unregistered")]
    async with Env("x5", {}, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("broke", "Call a model whose mock script does not exist.")
        state.wake()
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "failed" and d["run"]["termination_reason"] == "provider_error", f"{d['run']['status']}/{d['run']['termination_reason']}")
        check("not registered" in (d["run"]["error"] or ""), f"unhelpful error: {d['run']['error']}")
        budget = d["session"]["budget"]
        check(budget["spent_usd"] == 0 and budget["reserved_usd"] == 0, f"budget leaked: {budget}")
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM usage_ledger")["n"] == 0, "usage recorded for failed call")
        check(any(e["type"] == "run.finished" and e["payload"]["status"] == "failed" for e in d["events"]), "run.finished missing")
        reply = state.db.fetchone("SELECT * FROM messages WHERE reply_to = ?", (out["message_id"],))
        check(reply is not None and reply["sender_kind"] == "agent", "failure reply not recorded")
        check(state.service.audit_verify()["ok"], "audit chain broken")


async def test_paused_agent_queues_messages_until_resumed():
    scripts = {"x-p": lambda m, t: final("worked after resume")}
    agents = [agent_spec("worker", "x-p")]
    async with Env("x6", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        state.service.update_agent("worker", {"status": "paused"})
        with pytest.raises(Conflict):
            state.service.assign("worker", "This assignment must be refused while paused.")
        msg = state.service.send_message_to_agent("worker", "Queued message while paused.", sender_kind="human")
        state.wake()
        await asyncio.sleep(0.35)
        row = state.db.fetchone("SELECT * FROM messages WHERE id = ?", (msg["id"],))
        check(row["status"] == "queued" and row["run_id"] is None, f"paused agent dispatched work: {dict(row)}")
        state.service.update_agent("worker", {"status": "active"})
        state.wake()
        await wait_until(lambda: state.db.fetchone("SELECT status FROM messages WHERE id = ?", (msg["id"],))["status"] == "answered", what="queued message answered after resume")
        check(len(state.service.list_runs()) == 1, "unexpected extra runs")
        check(state.service.list_runs()[0]["status"] == "completed", "resumed run did not complete")


async def test_max_parallel_bounds_children_and_root_runs_are_serial():
    active_children = 0
    peak_children = 0

    async def slow_child(messages, tools):
        nonlocal active_children, peak_children
        if turns(messages) > 0:
            return final("unreachable")
        active_children += 1
        peak_children = max(peak_children, active_children)
        await asyncio.sleep(0.18)
        active_children -= 1
        return final("child finished")

    def lead(messages, tools):
        if turns(messages) == 0:
            return calls(
                ("delegate", {"role": "slow-one", "brief": brief("Parallel slot test child one", ["src"])}),
                ("delegate", {"role": "slow-two", "brief": brief("Parallel slot test child two", ["src"])}),
                ("delegate", {"role": "slow-one", "brief": brief("Parallel slot test child three", ["src"])}),
            )
        return final("all children joined")

    root_active = 0
    peak_roots = 0

    async def slow_root(messages, tools):
        nonlocal root_active, peak_roots
        root_active += 1
        peak_roots = max(peak_roots, root_active)
        await asyncio.sleep(0.15)
        root_active -= 1
        return final("root finished")

    scripts = {"x-lead": lead, "x-slow": slow_child, "x-root": slow_root}
    agents = [
        agent_spec("lead", "x-lead", roles=["slow-one", "slow-two"], max_parallel=2, max_dispatches=4),
        agent_spec("slow-one", "x-slow"),
        agent_spec("slow-two", "x-slow"),
        agent_spec("serial", "x-root"),
    ]
    async with Env("x7", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("lead", "Run three delegations with max_parallel set to two.")
        out_a = state.service.assign("serial", "First serial root assignment for the same agent.")
        out_b = state.service.assign("serial", "Second serial root assignment for the same agent.")
        state.wake()
        d = await wait_run(state, out["run_id"], timeout=15)
        da = await wait_run(state, out_a["run_id"], timeout=15)
        db_ = await wait_run(state, out_b["run_id"], timeout=15)
        check(d["run"]["status"] == "completed" and da["run"]["status"] == "completed" and db_["run"]["status"] == "completed", "runs did not all complete")
        check(peak_children == 2, f"max_parallel should bound children at 2, peak was {peak_children}")
        check(peak_roots == 1, f"root runs for one agent overlapped, peak was {peak_roots}")
        check(len([r for r in d["tree"] if r["depth"] == 1]) == 3, "expected 3 children queued over time")


async def test_multiple_approvals_in_one_turn_resume_one_by_one():
    (files := dict(BASE_FILES)).update({".env": "ROOT_ENV_SECRET=top-secret-root\n"})

    def reader(messages, tools):
        if turns(messages) == 0:
            return calls(
                ("read_file", {"path": "secrets/prod.env"}),
                ("read_file", {"path": ".env"}),
            )
        return final("both reads decided")

    scripts = {"x-reader": reader}
    agents = [agent_spec("reader", "x-reader")]
    async with Env("x8", scripts, agents, files) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("reader", "Read two sensitive files; each needs its own approval.")
        state.wake()
        await wait_until(lambda: len(state.service.list_approvals("pending")) == 2, what="two pending approvals")
        pending = state.service.list_approvals("pending")
        first = next(a for a in pending if a["request"].get("path") == "secrets/prod.env")
        second = next(a for a in pending if a["request"].get("path") == ".env")
        state.service.decide_approval(first["id"], "approve", "first ok")
        state.wake()
        await wait_until(
            lambda: state.service.get_run(out["run_id"])["run"]["status"] == "waiting_approval"
            and len(state.service.list_approvals("pending")) == 1,
            what="run suspended again on the second approval",
        )
        check(len(state.service.list_approvals("pending")) == 1 and state.service.list_approvals("pending")[0]["id"] == second["id"], "wrong approval pending")
        state.service.decide_approval(second["id"], "deny", "second no")
        state.wake()
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "completed", f"status {d['run']['status']}")
        check(len(d["approvals"]) == 2 and {a["status"] for a in d["approvals"]} == {"approved", "denied"}, "approval states wrong")
        ev = [e for e in d["evidence"] if e["path"] == "secrets/prod.env"]
        check(len(ev) == 1, "first approved read should have evidence")
        check(not [e for e in d["evidence"] if e["path"] == ".env"], "denied file recorded evidence")
        last_msgs = model_requests(state, "x-reader")[-1]["messages"]
        outs = tool_messages(last_msgs)
        check(len(outs) == 2 and outs[0]["is_error"] is False and outs[1]["is_error"] is True, "tool error flags wrong")
        check("top-secret-root" not in joined(last_msgs), "denied secret leaked")
        check(state.service.audit_verify()["ok"], "audit broken")
