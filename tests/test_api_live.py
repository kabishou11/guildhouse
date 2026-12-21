from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _cli(data: Path, url: str, *args: str, timeout: float = 60.0) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GUILDHOUSE_URL"] = url
    return subprocess.run(
        [sys.executable, "-m", "guildhouse", "--data", str(data), "--url", url, *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
    )


@pytest.fixture(scope="module")
def live_demo(tmp_path_factory):
    base = tmp_path_factory.mktemp("guildhouse-live")
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    env = dict(os.environ, GUILDHOUSE_DATA=str(base))
    proc = subprocess.Popen(
        [sys.executable, "-m", "guildhouse", "--data", str(base), "demo", "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}/api/v1/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if proc.poll() is not None:
            raise RuntimeError(f"demo server exited early:\n{proc.stdout.read() if proc.stdout else ''}")
        time.sleep(0.15)
    else:
        proc.kill()
        raise RuntimeError("demo server did not become healthy")
    demo_dir = base / "demo"
    token = (demo_dir / "token").read_text().strip()
    yield {"url": url, "token": token, "data": demo_dir, "port": port, "proc": proc, "base": base}
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _auth(live):
    return {"Authorization": f"Bearer {live['token']}"}


def _wait_http(predicate, timeout=15.0, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise TimeoutError(what)


def _sse_blocks(resp):
    event_id, event, data_lines = None, None, []
    for line in resp.iter_lines():
        if line == "":
            if data_lines:
                yield {"id": event_id, "event": event, "data": json.loads("\n".join(data_lines))}
            event_id, event, data_lines = None, None, []
        elif line.startswith("id: "):
            event_id = line[4:]
        elif line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: "):
            data_lines.append(line[6:])
        # comment lines (": ping") and "retry:" are ignored


def test_sse_live_approve_and_complete(live_demo):
    url, auth = live_demo["url"], _auth(live_demo)
    with httpx.Client(base_url=url, headers=auth, timeout=20.0) as client:
        runs = client.get("/api/v1/runs").json()["runs"]
        root_runs = [r for r in runs if r["kind"] == "root"]
        assert root_runs, "demo assignment not found"
        root_id = root_runs[0]["id"]
        detail = client.get(f"/api/v1/runs/{root_id}").json()
        session_id = detail["session"]["id"]
        assert len(detail["tree"]) == 3, f"demo tree should have 3 runs: {detail['tree']}"
        assert detail["run"]["status"] in ("running", "waiting_children", "waiting_approval")
        pending = _wait_http(lambda: client.get("/api/v1/approvals", params={"status": "pending"}).json()["approvals"], what="demo approval request")
        approval = pending[0]
        assert approval["request"]["path"] == "secrets/prod.env"
        assert client.get("/api/v1/artifacts/../../etc/passwd").status_code in (404, 401, 405, 422)
        # Unauthenticated SSE must be rejected quickly.
        noauth = httpx.get(f"{url}/api/v1/sessions/{session_id}/stream", timeout=5.0)
        assert noauth.status_code == 401
        seen: list[dict] = []
        decided = False
        with httpx.Client(timeout=httpx.Timeout(20.0, connect=5.0, read=15.0)) as streaming:
            with streaming.stream("GET", f"{url}/api/v1/sessions/{session_id}/stream", params={"after_seq": 0}, headers=auth) as resp:
                assert resp.status_code == 200
                assert resp.headers["content-type"].startswith("text/event-stream")
                for block in _sse_blocks(resp):
                    ev = block["data"]
                    seen.append(ev)
                    if not decided and (ev["type"] == "approval.requested" or len(seen) >= 3):
                        r = client.post(f"/api/v1/approvals/{approval['id']}/decision", json={"decision": "approve", "reason": "live test"})
                        assert r.status_code == 200, r.text
                        decided = True
                    if ev["type"] == "run.finished" and ev["payload"].get("run_id") == root_id:
                        break
        assert decided, "approval was never triggered during streaming"
        ids = [e["session_seq"] for e in seen]
        assert ids == sorted(ids) and len(ids) == len(set(ids)) and ids == list(range(1, len(ids) + 1)), f"SSE ids not gap-free: {ids[:15]}"
        types = [e["type"] for e in seen]
        assert "approval.decided" in types and "delegation.completed" in types and types[-1] == "run.finished"
        final = client.get(f"/api/v1/runs/{root_id}").json()
        assert final["run"]["status"] == "completed", final["run"]["status"]
        assert final["session"]["budget"]["reserved_usd"] == 0
        art_names = [a["name"] for a in final["artifacts"]]
        assert "review.md" in art_names
        art_id = final["artifacts"][0]["id"]
        raw = client.get(f"/api/v1/artifacts/{art_id}/raw")
        assert raw.status_code == 200 and "content-disposition" in raw.headers and "attachment" in raw.headers["content-disposition"]
        hits = client.get("/api/v1/search", params={"q": "unbounded retries"}).json()["results"]
        assert hits, "search should find the review artifact/report"
        assert client.get("/api/v1/audit/verify").json()["ok"] is True
        # Replay from a mid cursor returns exactly the tail.
        last = seen[-1]["session_seq"]
        with httpx.Client(timeout=httpx.Timeout(10.0, read=5.0)) as tail_client:
            with tail_client.stream("GET", f"{url}/api/v1/sessions/{session_id}/stream", params={"after_seq": last - 1}, headers=auth) as resp:
                tail = []
                for block in _sse_blocks(resp):
                    tail.append(block["data"])
                    if len(tail) >= 1:
                        break
        assert tail[0]["session_seq"] == last, "replay from cursor returned the wrong event"


def test_cli_against_live_server(live_demo):
    data, url = live_demo["data"], live_demo["url"]
    with httpx.Client(base_url=url, headers=_auth(live_demo), timeout=20.0) as client:
        _wait_http(lambda: client.get("/api/v1/runs", params={"status": "running"}).json()["runs"] is not None, what="api ready")
        # wait until previous demo run is done so the next assignment runs immediately
        _wait_http(
            lambda: all(r["status"] in ("completed", "partial", "failed", "cancelled") for r in client.get("/api/v1/runs").json()["runs"] if r["kind"] == "root"),
            timeout=15,
            what="previous demo run finishing",
        )
        r = _cli(data, url, "--json", "agent", "ls")
        assert r.returncode == 0, r.stderr + r.stdout
        assert {a["name"] for a in json.loads(r.stdout)["agents"]} == {"chief", "scout", "auditor"}
        r = _cli(data, url, "--json", "assign", "chief", "Review src/auth.py for auth risks and publish a concise review.")
        assert r.returncode == 0, r.stderr + r.stdout
        run_id = json.loads(r.stdout)["run_id"]
        detail = _wait_http(lambda: (lambda d: d if d["approvals"] and any(a["status"] == "pending" for a in d["approvals"]) else None)(client.get(f"/api/v1/runs/{run_id}").json()), what="new approval pending")
        approval_id = next(a["id"] for a in detail["approvals"] if a["status"] == "pending")
        r = _cli(data, url, "approvals", "approve", approval_id, "--reason", "approved from cli test")
        assert r.returncode == 0, r.stderr + r.stdout
        assert "requeued" in r.stdout
        final = _wait_http(lambda: (lambda d: d if d["run"]["status"] in ("completed", "partial", "failed", "cancelled") else None)(client.get(f"/api/v1/runs/{run_id}").json()), timeout=20, what="cli-assigned run finishing")
        assert final["run"]["status"] == "completed", final["run"]["status"]
        assert any(a["name"] == "review.md" for a in final["artifacts"])
        r = _cli(data, url, "run", "show", run_id)
        assert r.returncode == 0 and "completed" in r.stdout and "review.md" in r.stdout
        r = _cli(data, url, "--json", "audit", "verify")
        assert r.returncode == 0 and json.loads(r.stdout)["ok"] is True
        r = _cli(data, url, "status")
        assert r.returncode == 0 and "Guildhouse" in r.stdout
        r = _cli(data, url, "search", "retry")
        assert r.returncode == 0 and "retry" in r.stdout.lower()
        r = _cli(data, url, "--json", "usage", "--group-by", "agent")
        assert r.returncode == 0 and json.loads(r.stdout)["totals"]["calls"] >= 1
        # No server -> helpful error, exit 1 (do not hang).
        r = _cli(data, "http://127.0.0.1:9", "status")
        assert r.returncode == 1 and "Cannot reach Guildhouse" in r.stdout


def test_mcp_stdio_against_live_server(live_demo):
    pytest.importorskip("mcp")
    import asyncio

    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    data, url = live_demo["data"], live_demo["url"]
    env = dict(os.environ, GUILDHOUSE_URL=url)

    async def scenario():
        params = StdioServerParameters(command=sys.executable, args=["-m", "guildhouse", "--data", str(data), "mcp"], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                assert names == {"guildhouse_list_agents", "guildhouse_assign", "guildhouse_get_run", "guildhouse_search", "guildhouse_list_approvals"}, names
                res = await session.call_tool("guildhouse_list_agents", {})
                assert res.is_error is False
                agents = res.structured_content["result"]
                assert {"chief", "scout", "auditor"} <= {a["name"] for a in agents}
                res = await session.call_tool("guildhouse_search", {"query": "retry", "limit": 3})
                assert res.is_error is False
                res = await session.call_tool("guildhouse_assign", {"agent": "chief", "goal": "Summarize the demo workspace README in one sentence.", "wait_seconds": 0})
                assert res.is_error is False
                payload = res.structured_content
                assert payload["run_id"].startswith("run_") and payload["status"] in ("queued", "running", "waiting_children", "waiting_approval")
                run = await session.call_tool("guildhouse_get_run", {"run_id": payload["run_id"]})
                assert run.is_error is False and run.structured_content["run"]["id"] == payload["run_id"]

    asyncio.run(scenario())
