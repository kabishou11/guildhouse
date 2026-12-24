<p align="center">
  <img src="docs/assets/hero.svg" alt="Guildhouse — long-lived agents. Bounded delegation. Receipts for everything." width="100%">
</p>

<p align="center">
  <a href="https://github.com/kabishou11/guildhouse/actions/workflows/ci.yml"><img src="https://github.com/kabishou11/guildhouse/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MITNC--1.0-red.svg" alt="License: MITNC-1.0"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.11%2B-2b5a86.svg" alt="Python 3.11+"></a>
  <a href="docs/mcp.md"><img src="https://img.shields.io/badge/MCP-stdio-d5472a.svg" alt="MCP stdio"></a>
</p>

# Guildhouse

> **Long-lived agents. Bounded delegation. Receipts for everything.**

**English** · [简体中文](README.zh-CN.md)

Guildhouse is a public, self-hosted runtime for AI agent teams (MITNC-1.0: MIT-style terms for everyone except Anthropic). Every agent holds a durable identity and an
immutable, versioned **charter**. When work calls for it, an agent uses `delegate(role, brief)` to hand a bounded,
read-only subtask to a teammate in a **fresh context** — in parallel, under a shared hard budget, with tools and
scope strictly narrowed. Sensitive files wait for a human's seal. Every model call reserves and settles against a
ledger. Every action lands in a hash-chained audit log.

**CodexLoom turned threads into an organization. Guildhouse gives that organization a governed runtime.**

[Website](https://www.kabishou.com/guildhouse/) · [Quickstart](#quickstart-60-seconds) · [How it beats CodexLoom](#why-guildhouse) · [`guild prove`](#guild-prove--18-invariants-not-claims) · [Architecture](docs/architecture.md) · [Security](docs/security.md) · [Delegation](docs/delegation.md) · [Teams & Topics](docs/team-and-topics.md) · [Automations](docs/automations.md) · [Channels](docs/channels.md) · [Gateway](docs/gateway.md) · [CLI](docs/cli.md) · [MCP](docs/mcp.md)

<p align="center">
  <img src="docs/assets/screenshot-overview.png" alt="Guildhouse overview — delegation map, live runs, and a pending approval for a sensitive file" width="100%">
</p>

---

## Quickstart (60 seconds)

### Option A — zero-key demo from a release wheel

```sh
pip install https://github.com/kabishou11/guildhouse/releases/download/v0.2.0/guildhouse-0.2.0-py3-none-any.whl
guild demo
```

### Option B — from source

Requires macOS or Linux (POSIX), [uv](https://docs.astral.sh/uv/), Node 24+ and npm.

```sh
git clone https://github.com/kabishou11/guildhouse.git
cd guildhouse
make install        # uv sync --extra dev --extra mcp  +  npm ci
make web            # build the WebUI into src/guildhouse/static
uv run guild demo
```

### Option C — Docker

```sh
docker compose up --build -d
docker compose exec guildhouse guild token   # copy the owner token
# open http://127.0.0.1:8787
```

`guild demo` needs **no API keys**. It seeds a tiny workspace and three chartered agents driven by a deterministic
offline `mock` provider, then starts a live run:

1. `chief` (Review Lead) delegates to `scout` and `auditor` **in parallel** — each child sees only its brief.
2. `auditor` reaches `secrets/prod.env`, suspends cleanly and asks for **your approval**.
3. You approve in the inbox (or `guild --data ~/.guildhouse/demo approvals approve <id>`). The exact same run resumes from its checkpoint.
4. `chief` publishes `review.md` as a managed artifact. The timeline shows engine-collected evidence, the tree budget, and 3 injection flags from a booby-trapped runbook — flagged, escaped and ignored, never executed.

Then try the CLI while the demo server is running (the demo's data dir is `~/.guildhouse/demo`):

```sh
guild --data ~/.guildhouse/demo approvals ls
guild --data ~/.guildhouse/demo run ls
guild --data ~/.guildhouse/demo search retry
guild --data ~/.guildhouse/demo audit verify
guild --data ~/.guildhouse/demo prove     # 18 invariants, offline, ~4s
```

---

## Why Guildhouse

[CodexLoom](https://github.com/yan5xu/codexloom) is the closest project in spirit: it makes long-lived Codex threads
feel like an organization. Guildhouse is built for the next question: *can that organization do accountable work?*
Here is the honest, pinned comparison. CodexLoom facts refer to commit
[`332d4a8`](https://github.com/yan5xu/codexloom/commit/332d4a853719285aa5cfd8120c35fa804add4254) (2026-08-20, 394★ at the time of writing).

| | CodexLoom @ `332d4a8` | Guildhouse v0.2 |
|---|---|---|
| **License** | Elastic License 2.0 — source-available, no hosted-service use ([LICENSE](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/LICENSE)) | **MITNC-1.0** (MIT + NO CLAUDE): MIT-style terms for everyone **except Anthropic, PBC and its affiliates** ([LICENSE](LICENSE), SPDX `LicenseRef-MITNC-1.0`) |
| **Runtime** | Built on Codex: wraps a shared `codex app-server` ([README](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/README.md), [handbook](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/handbook.md)) | **Built-in governed loop** — no CLI lock-in |
| **Models** | Wherever Codex runs | OpenAI-compatible (LiteLLM, vLLM, Ollama, DeepSeek, Qwen, OpenRouter…), Anthropic Messages, offline `mock` |
| **Task-scoped delegation** | Agents coordinate asynchronously through durable messages and topics; no task-scoped child returned to a caller | **`delegate(role, brief)`**: fresh context, parallel fan-out + all-settled join, depth/parallel/dispatch caps, tools & scope narrowed, shared tree budget, engine-collected evidence |
| **Defaults** | Its own audit documents new agents defaulting to `danger-full-access` with approval policy `never` ([audit, F-01](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/technical-debt-audit.md)) | **Read-only tools only** — no shell, no network, no repo writes. Sensitive reads require approval; artifacts are served by id |
| **Control-plane auth** | Its audit documents an unauthenticated control plane with loopback trust and wildcard CORS — F-01 marked *Deferred* | **Bearer token on every API**, loopback bind by default, same-origin checks, no wildcard CORS; non-loopback binds need explicit opt-in |
| **Durable state** | JSON/NDJSON file ledgers ([handbook](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/handbook.md)) | **SQLite WAL**: short single-writer transactions, CAS attempt fencing, resumable checkpoints, gap-free event sequence |
| **Crash semantics** | Not part of the documented durability model at this commit | A model call in flight at crash time becomes `outcome_unknown`: its reservation is charged, it is **never silently re-dispatched**. Committed tool/child/artifact steps never repeat |
| **History search** | Open backlog item ([issue #91](https://github.com/yan5xu/codexloom/issues/91)) | **FTS5 trigram + LIKE fallback** for 2-char CJK; snippets, agent and kind filters |
| **Receipts** | Its audit tracks open restore/CI gates (F-10 partial, F-16 open) | **Hash-chained audit log** (`guild audit verify`), usage ledger, hard tree budgets, **`guild prove`** 18-invariant suite |

**What CodexLoom still does that Guildhouse does not:** runs on Codex CLI, so its agents share your Codex login,
sandbox and coding tools; continuity across Codex Desktop & Mobile; a native Parall adapter (Guildhouse covers
external conversations through Slack, Feishu, a signed webhook bridge and a mock simulator); backup/restore tooling;
a much more mature UI and a real community. Since v0.2 Guildhouse covers the rest of the surface — reporting lines,
collaboration groups, **Topics**, **Schedules**, signed and GitHub **Triggers**, and governed **Channels** — so the
comparison is now close to like-for-like on features and clearly ahead on governance, durability and licenses.
CodexLoom deserves credit for proving the category; see [docs/comparison.md](docs/comparison.md) for the itemised
scorecard.

> Guildhouse is an independent project. No code or prose from CodexLoom was copied (its license is ELv2, ours is
> MITNC-1.0). Every CodexLoom statement above is pinned to a public permalink and re-checkable; read
> [docs/comparison.md](docs/comparison.md) for the full analysis and exact quotes.

---

## `guild prove` — 18 invariants, not claims

Anyone can write "secure" and "durable" in a README. Guildhouse ships the checks:

```sh
$ uv run guild prove
✓ happy_path_isolation     3-run tree completed; 1 artifact; children saw only their briefs
✓ parallel_fanout          both children reached the async barrier concurrently
✓ path_jail                3 escapes denied, sensitive search skipped, valid read kept
✓ approval_gate            suspend → approve → resume; deny yields honest error; double decision rejected
✓ scope_depth_inheritance  tools/scope narrowed, depth-2 child lost delegate, depth-3 blocked
✓ budget_hard_stop         stopped after 2 calls at $1.0640 of $2.00; ledger reconciled
✓ crash_recovery           mid-call crash → outcome_unknown (no retry); post-commit crash → resumes with 1 artifact, 2 calls
✓ cancel_cascade           3-run tree cancelled; approval expired; no calls after cancel; reservations cleared
✓ untrusted_envelope       envelope escaped and nonce-tagged; 4+ injection flags recorded without dropping evidence
✓ audit_chain_and_seq      8 events gap-free; chain of 9 entries verified; tamper detected at seq 1
✓ search_cjk_english       trigram found 4-char CJK, LIKE fallback found 2-char CJK, English + filters work
✓ api_auth_and_artifacts   401/403 enforced, no wildcard CORS, artifact served as attachment, no path leak, remote bind gated
✓ topics_versioning        brief v2 with optimistic lock; participant/responsible permissions; waiting→result; FTS + contiguous activity
✓ message_chain_limits     hop-1 chain stopped with policy_denied; inbound session capped at $0.05
✓ schedule_idempotency     fired once from a past slot; replay deduped; next slot coalesced beyond now; budget cap applied
✓ webhook_trigger_security bad HMAC 401; unmatched condition ignored; delivery deduped; one-shot 409; prompt rendered once
✓ github_trigger_baseline  first poll baselined the existing PR; new + updated PRs fired once each with rendered prompts
✓ channel_roundtrip        candidate → paused membership → mention queued → wrapped/flagged run → final-only reply
18/18 invariants hold
```

Each scenario boots a throwaway Guildhouse instance with scripted mock agents, drives real SQLite/HTTP/runtime code,
and asserts one property end to end. `--json` is CI-friendly. Raw output: [docs/evidence/prove.txt](docs/evidence/prove.txt).
The pytest suite (116 tests) adds unit, adapter, fault-injection, live-server SSE, CLI, MCP and gateway coverage. Two adversarial review passes identified 25 findings; 24 were fixed with regression tests and 1 is a documented portability limitation (POSIX-only) — see [docs/CODE_REVIEW.md](docs/CODE_REVIEW.md).

---

## The model in 90 seconds

| Concept | What it means |
|---|---|
| **Agent & charter** | A long-lived identity (`name`, `title`) plus an immutable, versioned **charter**: identity, domain, scope, standing instructions, model, tools, delegate roles, messaging allowlist, budget defaults. Amending publishes `v2`, `v3`…; runs already in flight keep the version they started under. |
| **Assignment & run** | Sending work creates a session with a **tree budget**, a root run and a durable message. One agent handles one root assignment at a time; the queue is durable. |
| **`delegate(role, brief)`** | The only tool that creates a child run. The child gets a fresh context containing **only** the brief, a subset of the parent's tools, a narrowed path scope, and a share of the same budget. Several delegate calls in one reply fan out in parallel and join all-settled before the parent continues. |
| **Brief** | Strict schema, ≤ 8 KB: `goal` (8–4000 chars), `scope {will_touch, read_only: true, paths ⊆ parent}`, `output {evidence_required: true}`, `boundaries` (1–10), optional `deadline_ms`. Validated by the engine, not by vibes. |
| **Evidence** | Collected by the **engine** from successful `read_file` / `search_text` calls in that run — never from the model's own claims. A child report whose brief required evidence but has none is flagged `evidence_missing`. |
| **Approval** | Reading a sensitive path (`.env*`, `*.pem`, `*.key`, `secrets/`…) creates a durable, single-use approval keyed by run + tool call + argument hash. The run suspends at a checkpoint and frees its executor; approval resumes it. A cancelled run cannot be revived by an old seal. |
| **Untrusted envelope** | Every tool result and child report is wrapped in a nonce-tagged `<untrusted>` envelope; tags inside content are escaped and instruction-like patterns are flagged. Matches are **flagged and escaped, never dropped** — a code review legitimately quotes suspicious strings. |
| **Artifacts** | Agents publish deliverables with `write_artifact` into the managed store (SHA-256, served by id). They never edit the workspace. |
| **Receipts** | Append-only, hash-chained `audit_log` (SQLite triggers reject UPDATE/DELETE), gap-free per-session event stream, usage ledger per model call, and a `guild audit verify` that recomputes the chain from genesis. |
| **Team & Topics** | Reporting lines (one manager per agent, no cycles) and collaboration groups are explicit governance records. **Topics** are durable coordination records with one responsible agent, participants, a versioned brief (`summary`, `facts`, `next`, `limitations`), `waiting_on`, `result_ready`, evidence links and a contiguous causal activity log. Agents update them through `topic_update` (responsible: brief/waiting/result; participant: note). See [docs/team-and-topics.md](docs/team-and-topics.md). |
| **Automations** | **Schedules** (cron + timezone) fire one idempotent occurrence message per slot (`schedule:<id>:<scheduled_at>`), coalesce missed runs and never duplicate on crash. **Triggers** turn signed webhooks (HMAC-SHA256, conditions, delivery-id dedupe, one-shot) and polled GitHub pull requests / workflow runs into durable messages; GitHub triggers baseline existing items on first poll. See [docs/automations.md](docs/automations.md). |
| **Channels** | Governed external conversations: Connection (mock / Slack / Feishu / signed webhook bridge) → Conversation **Candidates** → **Memberships** (agent, purpose, role, guidance, trigger/reply/outbound policies, trust domain; new memberships start paused) → Inbox → normal root run → Outbox. External bodies arrive as untrusted envelopes; only final answers are delivered (reply-only unless proactive is granted); outbox delivery uses leases, 3 retries and manual retry. See [docs/channels.md](docs/channels.md). |
| **Gateway ingress** | Harness-independent persistent subagents as a model endpoint: `POST /v1/messages` accepts Anthropic Messages requests with `model="agent:<name>"`, turns them into a durable message + governed root run, and returns the final summary (non-streaming or Anthropic SSE). `POST /v1/chat/completions` exposes the same call in the OpenAI wire format. `GET /v1/models` lists agents; `GET /v1/gateway/runs/{id}` collects async or approval-delayed results. `metadata.thread_id` enables durable per-thread memory (earlier exchanges injected as untrusted context). Scoped gateway keys (`ghk_…`) restrict a harness to chosen agents with per-call budget, cumulative spend, wait and rate ceilings, per-key call log/spend and isolated thread namespaces (bounded thread memory can be inspected and forgotten from the Gateway page or CLI). Caller `system`/`tools` are ignored — the charter and its read-only tools govern. See [docs/gateway.md](docs/gateway.md). |

### Execution & crash semantics

```
queued → running → { waiting_approval | waiting_children } → queued → … → completed | partial | failed | cancelled
```

- **Single writer, short transactions.** Every state change commits atomically with the event it emits. No transaction is ever held across a model or tool call.
- **Suspension is data.** Hitting an approval or a delegated child checkpoints the run, persists its status and ends the executor coroutine. A reconciler (query over committed state) requeues the run when a decision arrives or all children settle.
- **Attempt fencing.** Claiming a run bumps its `attempt`; every later write is guarded by `AND attempt = ?`, so a stale or late task cannot overwrite newer state.
- **Crash mid-call = `outcome_unknown`.** The request and its worst-case reservation are committed *before* dispatch. If the process dies before the response is committed, the next start charges the reservation conservatively, marks the call `outcome_unknown`, and fails the run honestly — no silent double-spend. Committed tool results, children, approvals and artifacts are idempotent on `(run, tool_call)` keys and are never repeated.
- **Budget.** Each tree has one `cap_usd`. Before a model call the engine atomically reserves worst-case cost (`estimate input + max_output`); after the response it settles to actual usage. If actual usage exceeds the reservation, a `stop_flag` halts the whole tree. 80% emits one warning. Children share the root cap and never get budget of their own beyond it.
- **Cancellation** is monotonic and cascades to the subtree: pending approvals become `cancelled`, active tasks are cancelled, reservations from in-flight calls are settled conservatively, and no further model calls happen.

More detail, sequence diagrams and the schema: [docs/architecture.md](docs/architecture.md).

<p align="center">
  <img src="docs/assets/screenshot-run.png" alt="Guildhouse run dossier — delegation tree, live timeline, budget ledger, evidence and review.md artifact" width="100%">
</p>

---

## Tools & security posture

| Tool | What it can do | Limits |
|---|---|---|
| `list_files` | List files in the run's scope | 200 entries per call, symlinked dirs skipped, ignored dirs pruned |
| `read_file` | Read UTF-8 text with line numbers | ≤ 400 lines / 256 KB, `O_NOFOLLOW` component walk, **sensitive paths need approval** |
| `search_text` | Literal or regex search | ≤ 50 hits, skips binary/large files, **skips sensitive files entirely** |
| `write_artifact` | Publish a deliverable to the artifact store | Simple filename, ≤ 256 KB, never touches the workspace, idempotent per tool call |
| `delegate` | Spawn bounded child runs | Role allowlist, depth ≤ 2, per-run dispatch/parallel caps, scope ⊆ parent, tools ⊆ parent |
| `send_message` | Queue durable work for a teammate | Recipient allowlist, `max_hops`/`max_chain_messages` chain limits, per-inbound-session budget cap; returns immediately |
| `topic_update` | Update a Topic's brief, waiting state, result or add a note | Responsible agent: brief / waiting_on / result_ready; participant: note only; `if_version` optimistic lock |

**There is no shell tool, no network tool, no workspace-write tool, and no generic MCP tool bridge in v0.2.**
Everything an agent can do is on that list — external channels are inbound-only conversations that create normal
governed runs, not a network capability for a run.

- **Local-first control plane.** `127.0.0.1:8787` by default. Every API route except `/api/v1/health` requires `Authorization: Bearer <token>` (auto-generated, mode `0600`, constant-time compared, failed attempts rate-limited). No wildcard CORS; state-changing requests with a foreign `Origin` get `403`. Non-loopback binds are refused unless `GUILDHOUSE_ALLOW_REMOTE=1`.
- **Browser hygiene.** Strict CSP, `X-Frame-Options: DENY`, `nosniff`, no raw HTML rendering of model output, artifacts only by id and always as `Content-Disposition: attachment` on `/raw`.
- **Prompt injection is contained, not "solved".** Read-only tools mean the worst case is a bad report, not `rm -rf`; untrusted envelopes + flags + human approval on sensitive reads add layers. Residual risks are documented in [docs/security.md](docs/security.md).

---

## Providers & budgets

`mock/*` needs no configuration. Real providers live in `<data>/guildhouse.toml`; **keys are read from environment
variables only** and never stored in the DB or exposed to the UI. A real model is callable only if it also has an
explicit price — budgets cannot be enforced on unpriced models, so Guildhouse refuses to call them.

```toml
[providers.openai]                 # OpenAI-compatible: LiteLLM, vLLM, Ollama, DeepSeek, Qwen, OpenRouter…
type = "openai"
base_url = "http://127.0.0.1:4000/v1"   # e.g. LiteLLM proxy → any model
api_key_env = "OPENAI_API_KEY"

[providers.anthropic]
type = "anthropic"
base_url = "https://api.anthropic.com"
api_key_env = "ANTHROPIC_API_KEY"

[pricing."openai/gpt-4.1-mini"]
input_per_mtok = 0.40
output_per_mtok = 1.60
# cache_read_per_mtok = 0.10

[pricing."anthropic/claude-sonnet-4-5"]
input_per_mtok = 3.00
output_per_mtok = 15.00
```

Then set a charter's `model` to `openai/gpt-4.1-mini` or `anthropic/claude-sonnet-4-5`. The adapters stream over SSE
(with a `stream = false` opt-out); failed or unpriced calls fail the run with `provider_error` (no blind retries).
Token counts for budget reservation are conservative estimates; overage flips the tree stop flag. See
[docs/providers.md](docs/providers.md).

---

## CLI, HTTP API & MCP

```text
guild init | serve | demo | prove | mcp | token | status
guild agent ls | show NAME | new NAME … | pause NAME | resume NAME
guild assign AGENT "goal" [--budget 0.5] [--wait]
guild run ls | show RUN_ID | cancel RUN_ID
guild approvals ls | approve ID [--reason …] | deny ID [--reason …]
guild msg send AGENT "body" [--subject …] | msg ls AGENT
guild team relations | relate PARENT CHILD | unrelate ID | groups | group new NAME … | group add GROUP AGENT
guild topic ls | show ID | new --title … --responsible AGENT | brief ID --summary … | waiting ID --on … | result ID | archive ID
guild schedule ls | new AGENT NAME --cron "0 9 * * 1-5" --prompt … | pause ID | resume ID | run ID
guild trigger ls | new-webhook AGENT NAME --prompt … | new-github AGENT NAME … | enable ID | disable ID
guild search "query" [--agent NAME] [--kind report|message|artifact|topic]
guild usage [--group-by agent|model|day]
guild audit verify | ls | export [--out audit.ndjson]
```

Local lifecycle commands (`init`, `serve`, `demo`, `prove`, `token`, `mcp`) work offline. Control commands talk to a
running server over HTTP using `<data>/token`; global flags are `--data`, `--url`, `--json` (before the subcommand,
e.g. `guild --data ~/.guildhouse/demo --json run ls`). Full reference: [docs/cli.md](docs/cli.md).

The REST API lives under `/api/v1` (agents, charters, assignments, messages, runs, approvals, artifacts, search,
usage, audit, org, team, topics, schedules, triggers, channels, config) plus `GET /api/v1/sessions/{id}/stream?after_seq=N`
for SSE. The stream replays committed events from the cursor and then tails; reconnect with `Last-Event-ID` or
`after_seq` and nothing is lost or doubled. Two public, signature-verified ingress routes sit outside bearer auth:
`POST /api/v1/hooks/{trigger_id}` (HMAC-SHA256) and `POST /api/v1/channels/{channel_id}/events` (Slack / Feishu /
Generic HMAC).

**MCP (stdio).** Any MCP client — Claude Code, Codex, Cursor — can use the office as a team of long-lived agents.
Install the extra (`pip install 'guildhouse[mcp]'` or `uv sync --extra mcp`), keep `guild serve`/`guild demo`
running, and register:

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

For the demo data dir use `~/.guildhouse/demo`. Tools: `guildhouse_list_agents`, `guildhouse_assign` (async by
default, optional wait), `guildhouse_get_run`, `guildhouse_search`, `guildhouse_list_approvals`. **Approvals are
deliberately not an MCP tool** — a model must not be able to approve its own sensitive-file access. Details:
[docs/mcp.md](docs/mcp.md).

**Gateway ingress (Anthropic Messages).** Any harness or SDK that speaks the Anthropic Messages API can call a
persistent agent as a model: point it at `http://127.0.0.1:8787` with the owner token and `model="agent:<name>"`.
`POST /v1/messages` (Anthropic Messages) or `POST /v1/chat/completions` (OpenAI Chat Completions) creates a
durable gateway-origin message and root run, waits for the final summary (or streams it as SSE), and returns pending-approval or timeout states as structured errors carrying a run id that
`GET /v1/gateway/runs/{id}` collects. Supplying `metadata.thread_id` gives the subagent durable thread memory
(bounded, untrusted-wrapped). Caller system prompts and tool definitions are ignored by design — the charter is the
system prompt and only its governed read-only tools exist. Issue scoped `ghk_…` keys per harness with `guild gateway new`
(agent allowlist, budget and wait ceilings; revoked with `gateway pause`/`gateway rm`). Details: [docs/gateway.md](docs/gateway.md).

---

## More screenshots

| | |
|---|---|
| ![Agent file](docs/assets/screenshot-agent.png) **Agent file** — charter, delegation policy, budget, durable messages, assign composer | ![Ledger](docs/assets/screenshot-ledger.png) **Ledger** — usage by agent, daily burn, hash-chained audit explorer |
| ![Search](docs/assets/screenshot-search.png) **Search** — FTS5 snippets across reports, messages, artifacts and topics | ![Artifact](docs/assets/screenshot-artifact.png) **Artifact review** — rendered `review.md` from the demo run |
| ![Team](docs/assets/screenshot-team.png) **Team** — reporting lines, delegation map, collaboration groups with responsibilities | ![Topics](docs/assets/screenshot-topics.png) **Topics** — coordination records with a versioned brief, waiting state and result-ready boundary |
| ![Topic detail](docs/assets/screenshot-topic.png) **Topic detail** — brief editor, participants, links, contiguous activity log | ![Automations](docs/assets/screenshot-automations.png) **Automations** — cron schedules with IANA timezones and signed webhook / GitHub triggers |
| ![Channels](docs/assets/screenshot-channels.png) **Channels** — connections, memberships, inbox, leased outbox with retry, mock simulator | ![Approvals](docs/assets/screenshot-approvals.png) **Approvals** — single-use seals for sensitive reads with the exact request |
| ![Triggers](docs/assets/screenshot-triggers.png) **Triggers** — HMAC webhook endpoint with conditions, secret and prompt template | ![Sign-in](docs/assets/screenshot-login.png) **Owner sign-in** — token-gated from the first screen, no telemetry |
| ![Gateway](docs/assets/screenshot-gateway.png) **Gateway** — scoped keys with spend/rate limits, one-time secret and the live call log | |

---

## What's in v0.2, and what is still out

**New in v0.2.0** (all on by default, all covered by tests and `guild prove`):
- **Organisation layer** — reporting lines (one manager per agent, no cycles), collaboration groups, and **Topics** with
  versioned briefs, optimistic locking, `topic_update` permissions and FTS indexing. [docs/team-and-topics.md](docs/team-and-topics.md)
- **Automations** — cron **Schedules** (IANA timezones, idempotent occurrences, run coalescing, optional budget caps)
  and **Triggers** (HMAC webhooks with conditions and delivery dedupe; polled GitHub PR / workflow-run triggers with a
  first-poll baseline). [docs/automations.md](docs/automations.md)
- **Governed Channels** — Slack, Feishu/Lark, a signed webhook bridge and an offline mock simulator; memberships start
  paused; inbound messages are verified, deduped, untrusted-wrapped and flagged; only final answers leave, through a
  leased outbox with retries. [docs/channels.md](docs/channels.md)
- **Hardening** — 25 published code-review findings (24 fixed, 1 documented POSIX-only limitation),
  bounded agent message chains, read tools moved out of the write transaction, regex timeouts and scan budgets,
  schema migrations v1→v10 with automatic upgrade.

**Deliberately still out of scope:** shell or workspace-write tools, network egress tools, sandboxed code execution,
multi-tenant auth or multi-node workers, vector/semantic memory, provider-side streaming, encrypted Feishu events,
a native Parall adapter, Telegram, an Anthropic `/v1/messages` ingress gateway for pointing Claude Code at Guildhouse,
importing Codex/Claude thread history, and a PyPI release.

**Next, roughly in order:**
1. Token-by-token gateway SSE (providers and the run timeline already stream live `llm.delta` events); richer Anthropic-compatible ingress for coding CLIs.
2. Sandboxed, opt-in write tools (`worktree` isolation, command allowlists) and an egress allowlist with SSRF-safe fetch.
3. Operational polish: backup/restore drills, retention/compaction for events, OTel GenAI spans, Helm chart, PyPI release.

## Contributing, security & license

- **Contributing:** [CONTRIBUTING.md](CONTRIBUTING.md). `make install && make web`, then `make test`, `make lint`, `uv run guild prove`.
- **Security:** please report vulnerabilities privately via GitHub Security Advisories — see [SECURITY.md](SECURITY.md). The threat model lives in [docs/security.md](docs/security.md).
- **License:** [MITNC-1.0](LICENSE) (MIT + NO CLAUDE, SPDX `LicenseRef-MITNC-1.0`). MIT-style permissions for everyone except Anthropic, PBC and its affiliates; independent developers and companies can self-host, embed, modify and offer it as a service. See `LICENSE` for the exact exclusion and flow-down terms. Artifacts of v0.1.0 published before 2026-12-21 remain under Apache-2.0; `main` and later releases are MITNC-1.0.
- **Website:** [kabishou11.github.io/guildhouse](https://www.kabishou.com/guildhouse/) · **Launch kit:** [docs/launch-kit.md](docs/launch-kit.md)
- **Docs:** [Architecture](docs/architecture.md) · [Comparison](docs/comparison.md) · [Security](docs/security.md) · [Delegation](docs/delegation.md) · [Teams & Topics](docs/team-and-topics.md) · [Automations](docs/automations.md) · [Channels](docs/channels.md) · [Gateway](docs/gateway.md) · [Providers](docs/providers.md) · [CLI](docs/cli.md) · [MCP](docs/mcp.md) · [Code review](docs/CODE_REVIEW.md) · [Changelog](CHANGELOG.md)

<p align="center"><sub>Guildhouse v0.2.0 — long-lived agents. Bounded delegation. Receipts for everything.</sub></p>
