"""Regression tests for the second (security/concurrency) code-review pass (R-21..R-25)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from guildhouse.config import ensure_token
from guildhouse.jail import search_text
from guildhouse.policy import PolicyError, is_sensitive_path
from guildhouse.prove import (
    BASE_FILES,
    Env,
    agent_spec,
    call,
    check,
    final,
    wait_run,
    wait_until,
)
from guildhouse.service import BadRequest
from guildhouse.util import make_id, now_iso

# ---------------------------------------------------------------- R-21 chains


async def test_self_messaging_is_rejected_at_charter_validation():
    scripts = {"noop": lambda m, t: final("ok")}
    agents = [
        agent_spec("looper", "noop", tools=["send_message"], allow=["looper"]),
    ]
    async with Env("s-self", scripts, [agent_spec("plain", "noop")], BASE_FILES) as env:
        state = env.state
        assert state is not None
        with pytest.raises(BadRequest, match="cannot message itself"):
            state.service.create_agent(agents[0])
        with pytest.raises(BadRequest, match="cannot message itself"):
            state.service.create_charter("plain", {**agent_spec("plain", "noop")["charter"], "tools": ["read_file", "send_message"], "messaging": {"allow": ["plain"]}})


async def test_message_chain_hop_and_count_limits():
    def ping(messages, tools):
        t = sum(1 for m in messages if m.get("role") == "assistant")
        if t == 0:
            return call("send_message", {"to": "pong", "body": "ping -> pong", "subject": "hop"})
        return final("ping done")

    def pong(messages, tools):
        t = sum(1 for m in messages if m.get("role") == "assistant")
        if t == 0:
            return call("send_message", {"to": "ping", "body": "pong -> ping", "subject": "hop"})
        return final("pong done")

    scripts = {"c-ping": ping, "c-pong": pong}
    agents = [
        agent_spec("ping", "c-ping", tools=["send_message"], allow=["pong"], max_cost=2.0),
        agent_spec("pong", "c-pong", tools=["send_message"], allow=["ping"], max_cost=2.0),
    ]
    # tighten messaging policies after creation via new charters
    async with Env("s-chain", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        state.service.create_charter(
            "ping",
            {**agent_spec("ping", "c-ping", tools=["send_message"], allow=["pong"], max_cost=2.0)["charter"],
             "messaging": {"allow": ["pong"], "max_hops": 2, "max_chain_messages": 10, "inbound_budget_usd": 0.05}},
        )
        state.service.create_charter(
            "pong",
            {**agent_spec("pong", "c-pong", tools=["send_message"], allow=["ping"], max_cost=2.0)["charter"],
             "messaging": {"allow": ["ping"], "max_hops": 2, "max_chain_messages": 10, "inbound_budget_usd": 0.05}},
        )
        out = state.service.assign("ping", "Start a bounded message chain across two agents.")
        state.wake()
        d = await wait_run(state, out["run_id"], timeout=12)
        check(d["run"]["status"] == "completed", f"root run {d['run']['status']}")
        # Wait for the chain to settle: ping -> pong (hop 1) -> ping (hop 2, denied forwarding).
        def chain_settled():
            rows = state.db.fetchall("SELECT * FROM messages WHERE chain_id IS NOT NULL ORDER BY created_at ASC, id ASC")
            if len(rows) != 2:
                return None
            hop2_runs = state.db.fetchall(
                "SELECT r.* FROM runs r JOIN sessions s ON s.id = r.session_id WHERE s.chain_hop = 2 AND r.kind = 'root'"
            )
            if not hop2_runs or hop2_runs[0]["status"] != "completed":
                return None
            return rows

        msgs = await wait_until(chain_settled, timeout=12, what="message chain settling")
        check([m["chain_hop"] for m in msgs] == [1, 2], f"chain hops: {[m['chain_hop'] for m in msgs]}")
        check(len({m["chain_id"] for m in msgs}) == 1, "agent messages should share one chain id")
        check(all(m["chain_id"] is not None and m["source_run_id"] for m in msgs), "chain metadata missing")
        await asyncio.sleep(0.25)
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE chain_id IS NOT NULL")["n"] == 2, "chain did not stop at max_hops")
        hop2_run = state.db.fetchone(
            "SELECT r.id, r.session_id FROM runs r JOIN sessions s ON s.id = r.session_id WHERE s.chain_hop = 2 AND r.kind = 'root'"
        )
        d2 = state.service.get_run(hop2_run["id"])
        denied = [e for e in d2["events"] if e["type"] == "policy.denied"]
        check(denied and "hop limit" in denied[0]["payload"]["reason"], f"hop denial missing: {denied}")
        # Message-triggered sessions never receive the full charter cap.
        for row in state.db.fetchall("SELECT s.budget_cap_usd, s.chain_hop FROM sessions s WHERE s.chain_hop > 0"):
            check(row["budget_cap_usd"] <= 0.05 + 1e-9, f"inbound session cap {row['budget_cap_usd']} exceeds messaging.inbound_budget_usd")
        # No runaway sessions: 1 human root + 2 message-triggered roots.
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM sessions")["n"] == 3, "unexpected session count in chain")


async def test_message_chain_count_limit():
    def a_script(messages, tools):
        t = sum(1 for m in messages if m.get("role") == "assistant")
        if t == 0:
            return call("send_message", {"to": "agent-b", "body": "a to b"})
        return final("a done")

    def b_script(messages, tools):
        t = sum(1 for m in messages if m.get("role") == "assistant")
        if t == 0:
            return call("send_message", {"to": "agent-a", "body": "b to a"})
        return final("b done")

    scripts = {"cc-a": a_script, "cc-b": b_script}
    agents = [
        agent_spec("agent-a", "cc-a", tools=["send_message"], allow=["agent-b"]),
        agent_spec("agent-b", "cc-b", tools=["send_message"], allow=["agent-a"]),
    ]
    async with Env("s-chain2", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        for name, script, allow in (("agent-a", "cc-a", ["agent-b"]), ("agent-b", "cc-b", ["agent-a"])):
            state.service.create_charter(
                name,
                {**agent_spec(name, script, tools=["send_message"], allow=allow)["charter"],
                 "messaging": {"allow": allow, "max_hops": 5, "max_chain_messages": 2, "inbound_budget_usd": 0.2}},
            )
        out = state.service.assign("agent-a", "Run a chain that must stop after two agent messages.")
        state.wake()
        await wait_run(state, out["run_id"], timeout=8)
        await wait_until(
            lambda: state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE chain_id IS NOT NULL")["n"] == 2
            and state.db.fetchone("SELECT COUNT(*) AS n FROM runs WHERE status = 'completed'")["n"] >= 3,
            timeout=12,
            what="two-message chain settling",
        )
        await asyncio.sleep(0.3)
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE chain_id IS NOT NULL")["n"] == 2, "chain count limit not enforced")
        denied = state.db.fetchall("SELECT payload FROM events WHERE type = 'policy.denied'")
        check(any("chain limit reached" in str(r["payload"]) for r in denied), f"count-limit denial missing: {[dict(r) for r in denied]}")


# --------------------------------------------------------------- R-22 tools


def test_catastrophic_regex_is_bounded(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "evil.txt").write_text("a" * 34 + "!\n", encoding="utf-8")
    started = time.monotonic()
    with pytest.raises(PolicyError, match="timed out"):
        search_text(str(root), ["."], "(a|aa)+$", regex=True)
    check(time.monotonic() - started < 1.5, "regex timeout took too long")
    # Ordinary regexes still work.
    res = search_text(str(root), ["."], "a{10}", regex=True)
    check(len(res["hits"]) == 1, "normal regex search failed")


async def test_read_tools_run_off_the_event_loop_and_outside_write_tx(monkeypatch):
    import guildhouse.runtime as runtime_mod
    from guildhouse.jail import read_file as real_read_file
    from guildhouse.tools import ToolResult

    entered = threading.Event()

    def slow_execute(tool_name, args, workspace, scope_paths, deadline_s=None):
        entered.set()
        time.sleep(0.35)
        res = real_read_file(workspace, scope_paths, args.path, args.start_line, args.end_line)
        return ToolResult(content=res.text, evidence=[{"path": res.path, "line_start": res.start_line, "line_end": res.end_line, "excerpt": res.raw[:200], "source_tool": "read_file"}])

    monkeypatch.setattr(runtime_mod, "execute_read_tool", slow_execute)

    def reader(messages, tools):
        if sum(1 for m in messages if m.get("role") == "assistant") == 0:
            return call("read_file", {"path": "src/a.py"})
        return final("read complete")

    scripts = {"r-read": reader}
    agents = [agent_spec("reader", "r-read")]
    async with Env("s-io", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        out = state.service.assign("reader", "Read a file while we check the control plane stays responsive.")
        state.wake()
        await wait_until(lambda: entered.is_set(), what="slow read tool entered")
        # While the blocking read is in progress in a worker thread, the write lock and
        # the event loop must both remain available to API/reconciler work.
        t0 = time.monotonic()
        with state.db.write() as conn:
            conn.execute("SELECT 1").fetchone()
        lock_wait = time.monotonic() - t0
        check(lock_wait < 0.15, f"write lock was held during filesystem I/O ({lock_wait:.3f}s)")
        t1 = time.monotonic()
        await asyncio.sleep(0.01)
        check(time.monotonic() - t1 < 0.15, "event loop was blocked by tool I/O")
        d = await wait_run(state, out["run_id"])
        check(d["run"]["status"] == "completed", f"run status {d['run']['status']}")
        check(any(e["path"] == "src/a.py" for e in d["evidence"]), "evidence missing after async read")


# ------------------------------------------------------------- R-23 fairness


async def test_scheduler_does_not_starve_behind_paused_messages_or_runs():
    scripts = {"f-ok": lambda m, t: final("free agent done")}
    agents = [agent_spec("worker", "f-ok"), agent_spec("parks", "f-ok"), agent_spec("free", "f-ok")]
    async with Env("s-fair", scripts, agents, BASE_FILES) as env:
        state = env.state
        assert state is not None
        state.service.update_agent("parks", {"status": "paused"})
        # 25 queued messages for a paused agent would fill the old LIMIT 20 dispatch batch.
        for i in range(25):
            state.service.send_message_to_agent("parks", f"parked message {i}")
        good_msg = state.service.send_message_to_agent("worker", "message for the active worker")
        state.wake()
        await wait_until(
            lambda: state.db.fetchone("SELECT status FROM messages WHERE id = ?", (good_msg["id"],))["status"] == "answered",
            timeout=8,
            what="active worker message dispatched past parked queue",
        )
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM messages WHERE agent_id = (SELECT id FROM agents WHERE name='parks') AND status = 'queued'")["n"] == 25, "parked messages should stay queued")

        # 205 queued root runs for a paused agent would fill the old LIMIT 200 start batch.
        parks = state.db.fetchone("SELECT * FROM agents WHERE name = 'parks'")
        parks_charter = state.db.fetchone("SELECT * FROM charters WHERE agent_id = ? ORDER BY version DESC LIMIT 1", (parks["id"],))
        now = now_iso()
        with state.db.write() as conn:
            for i in range(205):
                sid, rid = make_id("ses"), make_id("run")
                conn.execute(
                    """INSERT INTO sessions (id, title, root_agent_id, budget_cap_usd, max_depth, status, next_seq, chain_id, chain_hop, created_at, updated_at)
                       VALUES (?, ?, ?, 1.0, 0, 'active', 1, ?, 0, ?, ?)""",
                    (sid, f"parked run {i}", parks["id"], sid, now, now),
                )
                conn.execute("INSERT INTO budget_trees (session_id, cap_usd, spent_usd, reserved_usd, stop_flag, warn_sent, updated_at) VALUES (?, 1.0, 0, 0, 0, 0, ?)", (sid, now))
                conn.execute(
                    """INSERT INTO runs (id, session_id, agent_id, charter_id, depth, kind, status, goal, brief, scope_paths, tools, checkpoint, created_at, updated_at)
                       VALUES (?, ?, ?, ?, 0, 'root', 'queued', ?, '{}', '["."]', '[]', '{}', ?, ?)""",
                    (rid, sid, parks["id"], parks_charter["id"], f"parked run {i}", now, now),
                )
        out = state.service.assign("free", "This active run must not be starved by 205 parked runs.")
        state.wake()
        d = await wait_run(state, out["run_id"], timeout=10)
        check(d["run"]["status"] == "completed", f"free run was starved: {d['run']['status']}")
        check(state.db.fetchone("SELECT COUNT(*) AS n FROM runs WHERE agent_id = ? AND status = 'queued'", (parks["id"],))["n"] == 205, "parked runs should stay queued")


# ------------------------------------------------------------- R-24 sensitive


def test_sensitive_predicate_covers_all_components():
    for path in ("secrets", "nested/secrets", ".secrets", "credentials", "a/b/credentials", ".env/notes.txt", "config/.env.local/settings.ini", "secrets/prod.env", "x.key", "cert.pem"):
        assert is_sensitive_path(path), path
    for path in ("src/secrets_helper.py", "src/credentials_helper.py", "docs/environment.md", "config.example.toml", "src/keys.ts"):
        assert not is_sensitive_path(path), path


def test_search_skips_file_literally_named_secrets(tmp_path):
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "secrets").write_text("FILE_NAMED_SECRETS_MARKER = 'hidden'\n", encoding="utf-8")
    (root / "src" / "ok.py").write_text("print('visible')\n", encoding="utf-8")
    res = search_text(str(root), ["."], "FILE_NAMED_SECRETS_MARKER")
    check(res["hits"] == [] and res["skipped_sensitive_files"] == 1, f"file named secrets was searched: {res}")


# ----------------------------------------------------------------- R-25 token


def test_token_file_race_does_not_replace_concurrent_writer(tmp_path):
    token_path = tmp_path / "token"
    token_path.write_text("", encoding="utf-8")

    def writer():
        time.sleep(0.06)
        token_path.write_text("late-writer-token\n", encoding="utf-8")

    t = threading.Thread(target=writer)
    t.start()
    try:
        got = ensure_token(tmp_path)
    finally:
        t.join()
    check(got == "late-writer-token", f"expected the writer's token, got {got!r}")
    check(token_path.read_text().strip() == "late-writer-token", "token file was overwritten")


def test_token_file_stuck_empty_fails_cleanly(tmp_path):
    token_path = tmp_path / "token"
    token_path.write_text("", encoding="utf-8")
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="exists but is empty"):
        ensure_token(tmp_path)
    check(time.monotonic() - started < 2.0, "empty-token wait took too long")
