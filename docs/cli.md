# CLI reference

The console script is `guild` (alias `guildhouse`). Global options go **before** the subcommand:

```text
guild [--data DIR] [--url URL] [--json] COMMAND [ARGS]
```

- `--data` (env `GUILDHOUSE_DATA`, default `~/.guildhouse`): data directory holding the DB, workspace, token and `guildhouse.toml`. `guild demo` uses `<data>/demo` as its data directory.
- `--url` (env `GUILDHOUSE_URL`): server URL for control commands. Defaults to `http://127.0.0.1:<port from config>`.
- `--json`: machine-readable output where supported by the command (`prove` also accepts `--json` after the subcommand).

## Local commands (no server needed)

| Command | What it does |
|---|---|
| `guild init` | Create data dir (0700), workspace, `guildhouse.toml`, and a 32-byte owner token (mode 0600). Idempotent. Prints the token. |
| `guild token` | Print the owner token for the data dir. |
| `guild serve [--host H] [--port P]` | Start the control plane, REST/SSE API and WebUI (default `127.0.0.1:8787`). Prints the URL and token. Non-loopback hosts require `GUILDHOUSE_ALLOW_REMOTE=1`. |
| `guild demo [--port 8787] [--open] [--no-serve]` | Seed the offline demo under `<data>/demo` (workspace, three agents, one fresh assignment) and serve it. `--no-serve` seeds and prints JSON ids only. |
| `guild prove [--only a,b] [--json]` | Run the 18 deterministic invariant scenarios in throwaway temp dirs. Exit 1 if any fails. |
| `guild mcp` | Run the MCP stdio server (needs the optional extra, e.g. `uv pip install 'guildhouse[mcp]'`). |
| `guild version` | Print the version. |

## Control commands (talk to a running server)

These resolve the token from `--data` / `GUILDHOUSE_TOKEN` and send it as a bearer token. If the server is not
running you get `Cannot reach Guildhouse at <url>` and exit code 1.

### Agents and charters

```sh
guild --data ~/.guildhouse agent ls
guild --data ~/.guildhouse agent show chief
guild --data ~/.guildhouse agent new reviewer \
  --title "Security Reviewer" \
  --identity "Careful security reviewer" \
  --domain "Auth and secret handling" \
  --model openai/gpt-4.1-mini \
  --tools list_files,read_file,search_text \
  --roles scout,auditor \
  --max-turns 10 --max-cost 0.8
guild --data ~/.guildhouse agent pause reviewer
guild --data ~/.guildhouse agent resume reviewer
```

`agent new` builds charter v1. To publish a new charter version use the WebUI (Amend charter) or `POST /api/v1/agents/{name}/charters` with the same charter object shape.

### Assigning work and inspecting runs

```sh
guild --data ~/.guildhouse assign chief "Review src/queue.py for unbounded retries and publish review.md" --budget 0.5
guild --data ~/.guildhouse assign chief "Summarize docs/runbook.md" --wait
guild --data ~/.guildhouse run ls --limit 20
guild --data ~/.guildhouse run show run_…
guild --data ~/.guildhouse run cancel run_…
```

- `--budget` lowers the tree cap for this assignment (must be ≤ the charter's `max_cost_usd`).
- `--wait` polls until the run is terminal. If an approval is needed it prints `guild approvals approve <id>` and keeps waiting (approve from another shell); after `--timeout` (default 180 s) it exits with code 2.

### Approvals

```sh
guild --data ~/.guildhouse approvals ls
guild --data ~/.guildhouse approvals approve apr_… --reason "allowed for this review, do not quote values"
guild --data ~/.guildhouse approvals deny apr_… --reason "not needed"
```

Decisions are single-use and audited; approving an already-decided or cancelled request returns `HTTP 409`.

### Messages, search, usage, audit

```sh
guild --data ~/.guildhouse msg send scout "Please map src/auth.py next"
guild --data ~/.guildhouse msg ls scout

guild --data ~/.guildhouse search "retry queue" [--agent chief] [--kind report|message|artifact]
guild --data ~/.guildhouse usage --group-by agent|model|day

guild --data ~/.guildhouse audit verify
guild --data ~/.guildhouse audit ls --limit 50
guild --data ~/.guildhouse audit export --out guildhouse-audit.ndjson
```

`status` prints totals, active runs, pending approvals and the latest runs:

```sh
guild --data ~/.guildhouse status
```

### Team, groups and topics

```sh
guild --data ~/.guildhouse team ls
guild --data ~/.guildhouse team relate chief scout            # scout reports to chief
guild --data ~/.guildhouse team unrelate rel_…
guild --data ~/.guildhouse team group-new release-crew --purpose "Ship releases"
guild --data ~/.guildhouse team group-add grp_… scout --responsibility "verifies queue changes"
guild --data ~/.guildhouse team group-rm grp_… scout
guild --data ~/.guildhouse team group-del grp_…

guild --data ~/.guildhouse topic ls [--status active|waiting|resolved|archived]
guild --data ~/.guildhouse topic new "Release 0.2 readiness" \
  --responsible chief --purpose "Coordinate readiness checks" --completion "Lead publishes verified brief" \
  --summary "Kickoff" --participant "scout::runs the checklist"
guild --data ~/.guildhouse topic show tpc_…
guild --data ~/.guildhouse topic brief tpc_… --summary "Checklist complete" --if-version 1
guild --data ~/.guildhouse topic waiting tpc_… "auditor sign-off"
guild --data ~/.guildhouse topic result tpc_… --note "Sign-off attached"
guild --data ~/.guildhouse topic link tpc_… --kind url --ref https://example.test/… --label "Checklist"
guild --data ~/.guildhouse topic archive tpc_… | topic reopen tpc_…
```

Participant removal, link removal and topic metadata edits use the REST API / UI (documented in
[team-and-topics.md](team-and-topics.md)).

### Schedules and triggers

```sh
guild --data ~/.guildhouse schedule ls
guild --data ~/.guildhouse schedule new "Morning triage" --agent scout \
  --cron "0 9 * * 1-5" --timezone Asia/Shanghai \
  --prompt "Triage the open queue and summarize the top three risks with evidence." --budget 0.2
guild --data ~/.guildhouse schedule run sch_…        # fire a manual occurrence now
guild --data ~/.guildhouse schedule pause sch_… | schedule resume sch_… | schedule rm sch_…

guild --data ~/.guildhouse trigger ls
guild --data ~/.guildhouse trigger new "Deploy failure page" --agent scout --kind webhook \
  --config '[{"path":"action","equals":"deploy_failed"}]' \
  --prompt-template "Deployment failed in {env} for {service}. Investigate and summarize."
guild --data ~/.guildhouse trigger show trg_…        # hook path, signing secret, poll state
guild --data ~/.guildhouse trigger enable trg_… | trigger disable trg_… | trigger rm trg_…
```

GitHub triggers use `--kind github_pull_request` or `github_workflow_run` with a `--config` JSON containing `repo` plus
filters (`base_branch`, `label`, `workflow`, `branch`, `conclusions`, `interval_s`, `token_env`, `fire_on_first_poll`).
Full semantics (HMAC verification, conditions, dedupe, baseline) are in [automations.md](automations.md).

### Gateway keys

```sh
guild --data ~/.guildhouse gateway keys
guild --data ~/.guildhouse gateway new release-bot --agent scout --agent auditor \
  --max-budget 0.25 --max-spend 5.00 --max-wait 60 --rate-limit 30
guild --data ~/.guildhouse gateway set gky_… --agent scout --max-budget 0.25 --max-spend 5 --max-wait 60 --rate-limit 30
guild --data ~/.guildhouse gateway pause gky_… | gateway resume gky_… | gateway rm gky_…
guild --data ~/.guildhouse gateway calls [--key analytics] [--limit 30]
guild --data ~/.guildhouse gateway threads [--agent scout] [--limit 50]
guild --data ~/.guildhouse gateway thread-rm gwt_…
```

`gateway set` updates a key's allowlist (`--agent` repeatable, `--all-agents` clears it) or limits (`0` clears a numeric
limit). `gateway calls` lists recent gateway model calls with key, caller, agent, run status and tree cost; `gateway
treads` shows stored thread-memory metadata and `gateway thread-rm` forgets one thread.
`gateway new` prints the `ghk_…` secret once; only a hash is stored. `gateway keys` shows limits, per-minute rate
and call count (`calls_total`). Scoped keys work on `POST /v1/messages` and `POST /v1/chat/completions` only, with
the allowed-agent / budget / wait / rate limits described in [gateway.md](gateway.md#scoped-gateway-keys).

## Demo data directory

`guild demo --data ~/.guildhouse` stores its state under `~/.guildhouse/demo`. Use that path for control commands,
MCP and `guild token` while the demo is what you are driving:

```sh
guild --data ~/.guildhouse/demo approvals ls
guild --data ~/.guildhouse/demo mcp
```

For a real office, run `guild init` / `guild serve` without the demo and use `~/.guildhouse` (or your own `--data`).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | API/connection/config error, or `prove` had failures, or `audit verify` failed |
| 2 | `assign --wait` timed out |
