"""MCP stdio server: lets Claude Code, Codex, Cursor or any MCP client use a
running Guildhouse instance as a team of long-lived agents.

Approval decisions are deliberately NOT exposed as MCP tools: a model must not
be able to approve its own sensitive-file access. Humans approve via WebUI or CLI.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

import httpx

from . import __version__
from .config import load_config

_MAX_WAIT = 120


def _resolve(data_dir: Path, url: str | None) -> tuple[str, str]:
    cfg = load_config(data_dir)
    token = os.environ.get("GUILDHOUSE_TOKEN") or cfg.token
    base = (url or os.environ.get("GUILDHOUSE_URL") or f"http://127.0.0.1:{cfg.port}").rstrip("/")
    if not token:
        raise RuntimeError(f"no API token found in {cfg.data_dir}; run `guild init` or set GUILDHOUSE_TOKEN")
    return base, token


class GuildhouseClient:
    def __init__(self, base: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(
            base_url=base,
            headers={"Authorization": f"Bearer {token}"},
            timeout=60.0,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = await self._client.get(path, params=params or {})
        if resp.status_code >= 400:
            raise RuntimeError(f"Guildhouse API {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        resp = await self._client.post(path, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Guildhouse API {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def list_agents(self) -> list[dict[str, Any]]:
        data = await self._get("/api/v1/agents")
        out = []
        for a in data["agents"]:
            ch = a["charter"]
            out.append(
                {
                    "name": a["name"],
                    "title": a["title"],
                    "status": a["status"],
                    "identity": ch["identity"],
                    "domain": ch["domain"],
                    "scope": ch["scope"],
                    "model": ch["model"],
                    "delegates": ch["delegates"].get("roles", []),
                    "audit_events": a["stats"]["runs_total"],
                }
            )
        return out

    async def assign(self, agent: str, goal: str, budget_usd: float | None, wait_seconds: int) -> dict[str, Any]:
        payload: dict[str, Any] = {"goal": goal}
        if budget_usd is not None:
            payload["budget_usd"] = float(budget_usd)
        out = await self._post(f"/api/v1/agents/{agent}/assign", payload)
        run_id = out["run_id"]
        deadline = time.monotonic() + max(0, min(int(wait_seconds), _MAX_WAIT))
        detail: dict[str, Any] | None = None
        while True:
            detail = await self._get(f"/api/v1/runs/{run_id}")
            run = detail["run"]
            waiting_on_human = run["status"] == "waiting_approval" and any(a["status"] == "pending" for a in detail["approvals"])
            if run["status"] in ("completed", "partial", "failed", "cancelled") or waiting_on_human or time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.5)
        run = detail["run"]
        pending = [
            {"approval_id": a["id"], "request": a["request"].get("summary", "")}
            for a in detail["approvals"]
            if a["status"] == "pending"
        ]
        result: dict[str, Any] = {
            "run_id": run_id,
            "session_id": detail["session"]["id"],
            "status": run["status"],
            "termination_reason": run["termination_reason"],
            "summary": run["summary"],
            "cost_usd": run["cost_usd"],
            "pending_approvals": pending,
            "artifacts": [{"id": a["id"], "name": a["name"], "size_bytes": a["size_bytes"]} for a in detail["artifacts"]],
            "note": "Read-only delegation. If status is waiting_approval, a human must approve in the Guildhouse WebUI or CLI; poll guildhouse_get_run for the result.",
        }
        return result

    async def get_run(self, run_id: str) -> dict[str, Any]:
        d = await self._get(f"/api/v1/runs/{run_id}")
        return {
            "run": {
                k: d["run"].get(k)
                for k in ("id", "agent_name", "status", "termination_reason", "goal", "summary", "error", "cost_usd", "turns", "flags", "depth", "parent_run_id")
            },
            "session": {
                "id": d["session"]["id"],
                "status": d["session"]["status"],
                "budget": d["session"]["budget"],
            },
            "tree": [
                {k: r.get(k) for k in ("id", "agent_name", "status", "depth", "parent_run_id", "cost_usd", "termination_reason")}
                for r in d["tree"]
            ],
            "approvals": [
                {"id": a["id"], "status": a["status"], "request": a["request"].get("summary", ""), "run_id": a["run_id"]}
                for a in d["approvals"]
            ],
            "artifacts": [{"id": a["id"], "name": a["name"], "mime": a["mime"], "size_bytes": a["size_bytes"]} for a in d["artifacts"]],
            "evidence": [
                {"path": e["path"], "line_start": e["line_start"], "line_end": e["line_end"], "excerpt": e["excerpt"][:240], "run_id": e["run_id"]}
                for e in d["evidence"][:20]
            ],
        }

    async def search(self, query: str, agent: str | None, kind: str | None, limit: int) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"q": query, "limit": max(1, min(int(limit), 50))}
        if agent:
            params["agent_id"] = agent
        if kind:
            params["kind"] = kind
        data = await self._get("/api/v1/search", params)
        return data["results"]

    async def list_approvals(self) -> list[dict[str, Any]]:
        data = await self._get("/api/v1/approvals", {"status": "pending"})
        return [
            {"id": a["id"], "agent": a["agent_name"], "request": a["request"].get("summary", ""), "run_id": a["run_id"], "created_at": a["created_at"]}
            for a in data["approvals"]
        ]


def build_server(data_dir: Path, url: str | None = None):
    try:
        from mcp.server.mcpserver import MCPServer
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise ImportError("MCP extra is not installed (need mcp>=2,<3); install with: pip install 'guildhouse[mcp]'") from exc

    base, token = _resolve(Path(data_dir), url)
    gh = GuildhouseClient(base, token)
    server = MCPServer(
        name="guildhouse",
        instructions=(
            "Guildhouse hosts long-lived, chartered agents. Use guildhouse_list_agents to see who exists, "
            "then guildhouse_assign to give one a clear, self-contained assignment. Work is read-only and "
            "budgeted; sensitive-file access requires a human approval that you cannot grant yourself. "
            "Poll guildhouse_get_run while a run is in progress."
        ),
        version=__version__,
    )

    @server.tool(
        name="guildhouse_list_agents",
        description="List the long-lived agents in Guildhouse with their identity, domain, scope and allowed delegate roles.",
    )
    async def guildhouse_list_agents() -> list[dict[str, Any]]:
        return await gh.list_agents()

    @server.tool(
        name="guildhouse_assign",
        description=(
            "Assign a task to a Guildhouse agent. Returns immediately with a run id unless wait_seconds > 0, in which case it "
            "polls up to wait_seconds for completion. If the returned status is waiting_approval, a human must approve in the "
            "Guildhouse UI/CLI; call guildhouse_get_run later to collect the result."
        ),
    )
    async def guildhouse_assign(agent: str, goal: str, budget_usd: float | None = None, wait_seconds: int = 20) -> dict[str, Any]:
        return await gh.assign(agent, goal, budget_usd, wait_seconds)

    @server.tool(
        name="guildhouse_get_run",
        description="Get a run's status, final summary, delegation tree, engine-collected evidence, artifacts, approvals and budget.",
    )
    async def guildhouse_get_run(run_id: str) -> dict[str, Any]:
        return await gh.get_run(run_id)

    @server.tool(
        name="guildhouse_search",
        description="Full-text search across Guildhouse messages, reports and artifacts. Returns snippets with references.",
    )
    async def guildhouse_search(query: str, agent: str | None = None, kind: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        return await gh.search(query, agent, kind, limit)

    @server.tool(
        name="guildhouse_list_approvals",
        description="List pending human approvals. Read-only: approval decisions must be made by a human in the Guildhouse UI or CLI.",
    )
    async def guildhouse_list_approvals() -> list[dict[str, Any]]:
        return await gh.list_approvals()

    return server, gh


def run_stdio(data_dir: Path, url: str | None = None) -> None:
    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    server, _gh = build_server(data_dir, url)
    server.run("stdio")
