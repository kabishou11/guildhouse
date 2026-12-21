# MCP integration

Guildhouse ships an MCP **stdio** server so coding agents (Claude Code, Codex, Cursor, …) can use a running Guildhouse
office as a team of long-lived agents.

## 1. Install the optional extra

```sh
# from a release wheel / pip install
pip install 'guildhouse[mcp]'          # or install the wheel, then: pip install 'mcp>=2,<3'
# from source
uv sync --extra mcp
```

The server uses the official MCP Python SDK v2 (`mcp>=2,<3`). The core package does not depend on it.

## 2. Have a Guildhouse server running

```sh
guild serve            # or: guild demo   (data dir: ~/.guildhouse/demo)
```

The MCP process is a thin HTTP client; it needs `GUILDHOUSE_URL` (default from config: `http://127.0.0.1:8787`) and
the owner token from `<data>/token` (or `GUILDHOUSE_TOKEN`).

## 3. Register the MCP server

For Claude Code:

```sh
claude mcp add guildhouse -- guild --data ~/.guildhouse mcp
# demo: claude mcp add guildhouse -- guild --data ~/.guildhouse/demo mcp
```

Generic JSON configuration (Claude Desktop, Cursor, and most clients):

```json
{
  "mcpServers": {
    "guildhouse": {
      "command": "guild",
      "args": ["--data", "/Users/you/.guildhouse", "mcp"],
      "env": { "GUILDHOUSE_URL": "http://127.0.0.1:8787" }
    }
  }
}
```

Codex (`~/.codex/config.toml`) uses its own table format; the command, args and env are the same:

```toml
[mcp_servers.guildhouse]
command = "guild"
args = ["--data", "/Users/you/.guildhouse", "mcp"]
env = { GUILDHOUSE_URL = "http://127.0.0.1:8787" }
```

If the server is not on the default port, set `GUILDHOUSE_URL` in `env` (and make sure it matches the token's data
directory — the demo's token lives in `~/.guildhouse/demo/token`).

## Tools

| Tool | Arguments | Behaviour |
|---|---|---|
| `guildhouse_list_agents` | — | Roster: name, title, status, identity, domain, scope, model, delegate roles, run count |
| `guildhouse_assign` | `agent`, `goal`, `budget_usd?`, `wait_seconds=20` | Creates a read-only assignment and returns `run_id`, `session_id`, `status`, `summary`, `cost_usd`, `artifacts`, `pending_approvals`. Polls up to `wait_seconds` (max 120). |
| `guildhouse_get_run` | `run_id` | Run status, summary, delegation tree, evidence excerpts, artifacts, approvals, budget |
| `guildhouse_search` | `query`, `agent?`, `kind?`, `limit=10` | Full-text archive search with snippets |
| `guildhouse_list_approvals` | — | Pending human approvals (read-only) |

## Why there is no `guildhouse_approve`

Approvals are the human authority boundary. Exposing a decision tool to a model would let an agent approve its own
sensitive-file read (possibly after prompt injection). Calls that need approval stay suspended; the MCP client sees
`status: "waiting_approval"` and a `pending_approvals` list. A human approves in the WebUI or with
`guild approvals approve <id>`; the MCP client then polls `guildhouse_get_run` (or the model calls it again later) to
collect the result.

## Example model workflow

1. `guildhouse_list_agents` → sees `chief` owns change review.
2. `guildhouse_assign(agent="chief", goal="Review PR #42 for concurrency risks and publish review.md", budget_usd=0.5, wait_seconds=20)`
   → `status: "waiting_approval"`, `pending_approvals: [{approval_id: "apr_…", request: "Read sensitive file `secrets/prod.env`"}]`.
3. The calling agent tells the human: "Approve `apr_…` in Guildhouse, then ask me to collect the result."
4. Human approves; model calls `guildhouse_get_run(run_id)` → `completed`, summary, artifacts, evidence.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `no API token found` | Pass the right `--data` (demo uses `~/.guildhouse/demo`) or set `GUILDHOUSE_TOKEN` |
| MCP extra not installed | `pip install 'mcp>=2,<3'` or install `guildhouse[mcp]` |
| `Cannot reach` / connection refused | Start `guild serve` or `guild demo`; check the port with `GUILDHOUSE_URL` |
| Client shows no tools | Ensure the client launched `guild --data … mcp` successfully; check its MCP logs (stdio servers must not print to stdout — Guildhouse logs only to stderr) |
