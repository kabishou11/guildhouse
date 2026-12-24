# Guildhouse vs CodexLoom — a pinned, checkable comparison

> Snapshot date: **2026-12-21**. CodexLoom facts refer to commit
> [`332d4a853719285aa5cfd8120c35fa804add4254`](https://github.com/yan5xu/codexloom/commit/332d4a853719285aa5cfd8120c35fa804add4254)
> ("`332d4a8`", 2026-08-20; 394 stars and last push 2026-08-20 when checked). Guildhouse facts refer to `v0.2.0`.
> The snapshot will age; the permalinks will not. Guildhouse is not affiliated with CodexLoom and contains no code or
> prose from it. CodexLoom is licensed under Elastic License 2.0; Guildhouse under MITNC-1.0 (MIT + NO CLAUDE).

## Sources

| What | Where |
|---|---|
| Product overview, quick start, supported integrations, "who is it for" | [CodexLoom README @ `332d4a8`](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/README.md) |
| Modules, CodexHost, storage layout (JSON/NDJSON), domain boundaries | [docs/handbook.md @ `332d4a8`](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/handbook.md) |
| Security / durability findings, including deferred and open items | [docs/technical-debt-audit.md @ `332d4a8`](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/docs/technical-debt-audit.md) |
| Elastic License 2.0 | [LICENSE @ `332d4a8`](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/LICENSE) |
| Open history-search backlog | [issue #91](https://github.com/yan5xu/codexloom/issues/91) |
| Guildhouse evidence | [`guild prove`](../docs/evidence/prove.txt), `tests/`, this repository |

Wording note: when a claim comes from CodexLoom's own audit we write *"its audit documents…"* rather than
characterising the project. "At this commit" matters — a later CodexLoom release may fix any of these items, and that
would be good news for users.

## Summary

| Dimension | CodexLoom @ `332d4a8` | Guildhouse v0.2 |
|---|---|---|
| License | Elastic License 2.0 (source-available; no hosted/managed service; no removing licence notices) | MITNC-1.0 (MIT-style for everyone except Anthropic, PBC and affiliates; SPDX `LicenseRef-MITNC-1.0`) |
| Category | Long-lived Codex threads organised into an agent "organization" | Long-lived chartered agents with a governed built-in runtime |
| Runtime | Built on Codex; wraps a shared `codex app-server` (its handbook's `CodexHost`) | Own loop: OpenAI-compatible, Anthropic Messages, offline mock |
| Multi-surface | Codex Desktop / Mobile / WebUI / CLI share one thread | WebUI (12 routes) / CLI / REST+SSE / MCP stdio; no desktop or mobile apps |
| Async collaboration | Durable Agent Messages, Topics, Schedules, GitHub Triggers, Needs You, Artifacts; Feishu / Slack / Parall | Durable messages (human→agent, agent→agent allowlist with hop/chain/budget caps), **Topics** (versioned brief, waiting/result-ready), **Schedules**, signed + GitHub **Triggers**, governed **Channels** (Slack, Feishu, signed webhook bridge, mock), approvals, artifacts. No native Parall adapter or Telegram |
| Organisation model | Agent Messages, Topics, organizational relationships (not enforced for routing), Lead / Internal / Interface roles as patterns | Reporting lines (one manager, no cycles), collaboration groups with responsibilities, Topics with responsible agent + participants; governance records, audited |
| Task-scoped delegation | Not part of the model: agents are peers with durable threads; there is no child run with fresh context returned to a caller | `delegate(role, brief)` — fresh-context child runs, parallel fan-out + all-settled join, narrowed tools/scope, shared budget, engine-collected evidence |
| Execution default | Its audit documents new agents defaulting to `danger-full-access` with `approvalPolicy: never` | Read-only tool list only; no shell / network / repo writes; sensitive paths require approval |
| Control-plane auth | Its audit documents an unauthenticated control plane, loopback trust and wildcard CORS; F-01 is marked **Deferred** | Bearer token on every route except health; loopback bind by default; same-origin checks; no wildcard CORS; explicit opt-in for remote binds |
| Durable state | JSON / NDJSON file ledgers | SQLite WAL, short single-writer transactions, CAS attempt fencing, resumable checkpoints |
| Search | Issue #91 (backlog) | FTS5 trigram + LIKE fallback (2-char CJK), filters and snippets |
| Audit & cost | Usage dashboard; its audit tracks restore/CI gaps (F-10 partial, F-16 open) | Hash-chained audit log with `verify`, usage ledger, tree-level hard budget reservations, 25-finding review (24 fixed), `guild prove` (18 invariants) |
| Proof | Not part of the repository at this commit | `guild prove`: 18 deterministic end-to-end invariants + 119 pytest tests, run in CI |

## 1. License

CodexLoom's [LICENSE](https://github.com/yan5xu/codexloom/blob/332d4a853719285aa5cfd8120c35fa804add4254/LICENSE) is
the Elastic License 2.0: source-available, with restrictions including not providing it to third parties as a hosted
or managed service.

Guildhouse is licensed under **[MITNC-1.0](https://github.com/the-shop/mitnc) (MIT + NO CLAUDE, SPDX
`LicenseRef-MITNC-1.0`)** — the license text lives in [LICENSE](../LICENSE). It grants MIT-style permissions (use,
copy, modify, merge, publish, distribute, sublicense, sell) to everyone **except "Excluded Parties"**: Anthropic, PBC,
its successors and affiliates, personnel/contractors acting for it, and crawlers, training/evaluation pipelines,
models, products and services owned or controlled by it. The exclusion includes an express text-and-data-mining
opt-out and flow-down: redistributions and derivative works must remain subject to Section 2.

For independent developers and companies this is as permissive as MIT — including the right to host it as a service
— with no field-of-use restriction like ELv2's hosted-service ban. It is **not OSI-approved open source** because of
the Anthropic exclusion; it is a source-available license with a targeted exclusion. If you are an Excluded Party you
receive no license under it; if you are anyone else, MIT-style terms apply. This section describes the license, it is
not legal advice.

Artifacts published in the v0.1.0 release (before 2026-12-21) remain under Apache-2.0; `main` and subsequent
releases are MITNC-1.0. No code or prose from CodexLoom (ELv2) was used in Guildhouse.

## 2. Runtime ownership and provider freedom

CodexLoom's README states it is built on Codex and "does not reimplement the agent runtime or duplicate thread
history". Its handbook describes a shared `CodexHost` process (one `codex app-server` serving N threads). That is a
smart way to inherit Codex's mature harness — and it ties the runtime's model access, tool execution and multi-surface
continuity to Codex.

Guildhouse owns a deliberately small loop instead:

- One normalized message format (`system` / `user` / `assistant+tool_calls` / `tool`).
- OpenAI Chat Completions adapter for any compatible endpoint (LiteLLM, vLLM, Ollama, DeepSeek, Qwen, OpenRouter…).
- Anthropic Messages adapter.
- `mock/*` deterministic scripts for the demo, the invariant suite and tests.

Owning the loop is what makes the guarantees below enforceable in one place: brief validation, fresh child contexts,
tool narrowing, approval suspension, budget reservation and honest crash semantics are all properties of *this*
executor. A wrapper can add policy around a foreign loop only where that loop exposes hooks.

## 3. Task-scoped delegation

CodexLoom's collaboration model is organisational: stable agents with their own primary thread exchange durable
Messages, coordinate in Topics, ask humans through Needs You and hand off files as Artifacts. Its README also notes
that Organization relationships "do not automatically enforce message routing", and Lead / Internal / Interface roles
are patterns expressed through Profile and relationships.

Guildhouse adds the other half — **work inside a task**:

- A parent model calls `delegate(role, brief)`. The engine validates the brief against a strict schema and the parent's
  charter (`roles`, depth, dispatch count, scope subset, tool subset).
- The child runs with a fresh context containing **only the brief** (proved in `happy_path_isolation`: the parent's
  task text never appears in the child's model requests).
- Multiple delegate calls in one assistant turn create all children in the same transaction and fan out in parallel
  (`parallel_fanout` uses an async barrier to prove real concurrency).
- The parent suspends (`waiting_children`); when every child is terminal the reconciler injects their reports as tool
  results and requeues the parent. A failed child is a result, not an abort (unit test
  `test_failed_child_is_a_result_not_an_abort`).
- Each report carries **evidence collected by the engine** from the child's own successful `read_file` / `search_text`
  calls (path, line range, excerpt, SHA-256) — never the model's self-reported citations. A brief that requires evidence
  but produced none is flagged `evidence_missing`.

Long-lived messaging still exists: humans can assign work (`assign`), and an agent whose charter allows it can queue a
durable message for a teammate with `send_message`. The recipient's run is dispatched when it becomes free, with the
same budget, approval and audit machinery. Agent-to-agent chains are bounded by the sender's charter
(`messaging.max_hops`, default 2 / max 5; `messaging.max_chain_messages`, default 4 / max 20) and every inbound
hop-zero chain gets a session budget cap (`inbound_budget_usd`, default $0.25); self-messaging is rejected
(`message_chain_limits`).

### 3.1 Organisation, automations and channels (v0.2 parity)

v0.2.0 adds the rest of the CodexLoom product surface, with governance layered on:

- **Reporting lines & groups** — one manager per agent, cycle-free, plus collaboration groups with per-member
  responsibilities. Changes are audited; the Team page edits them inline; the org graph drives the Overview map.
- **Topics** — durable coordination records: one responsible agent, participants with responsibilities, a versioned
  brief (`summary`, `facts`, `next`, `limitations`) with optimistic `if_version`, `waiting_on`, `result_ready`,
  evidence links, archive/reopen, a contiguous causal activity log, and FTS indexing. Agents update them through
  `topic_update` with engine-enforced permissions (responsible vs participant vs non-member).
- **Schedules** — cron expressions with IANA timezones, optional per-occurrence budget cap, pause/resume/run-now.
  Each slot produces at most one message (`occurrence_key = schedule:<id>:<scheduled_at>`); missed slots coalesce
  into one; crash-safe advance (`schedule_idempotency`).
- **Triggers** — signed webhooks (`POST /api/v1/hooks/{id}`, HMAC-SHA256, equality/in/exists conditions, delivery-id
  dedupe, one-shot, 64 KB cap) and polled GitHub pull-request / workflow-run triggers with filters, a first-poll
  baseline (so existing items do not fire), bounded seen state and error backoff
  (`webhook_trigger_security`, `github_trigger_baseline`).
- **Channels** — connections for Slack (Events API + `chat.postMessage`), Feishu/Lark (event subscription + tenant
  token + reply API), a generic signed webhook bridge and an offline mock simulator. Secrets are env-var references
  only. Conversation candidates never authorise anything; memberships start paused and carry purpose, role,
  guidance, `trigger_policy`, `reply_policy`, `outbound_policy` and `trust_domain`. Inbound bodies are verified,
  deduped in an inbox table, wrapped in untrusted envelopes and injection-flagged on the run. Only final answers are
  delivered, via a leased outbox (60 s lease, owner fencing, 3 attempts with exponential backoff, manual retry);
  proactive sends require `outbound_policy=proactive` (`channel_roundtrip`).

Differences that remain: CodexLoom's gateways also cover Parall; Guildhouse's Feishu adapter does not implement
encrypted events (verification-token events only); there is no Telegram. CodexLoom executes through Codex's full
coding harness; Guildhouse remains deliberately read-only until opt-in sandboxed write tools land.

## 4. Security defaults

From CodexLoom's own audit at the pinned commit:

- **F-01** (*Deferred*): "The control plane is unauthenticated and cross-origin writable". The audit's remediation table
  says: "Authentication, network binding, CORS, and principal separation remain open by explicit scope decision."
  The evidence section notes default binding to all interfaces, wildcard `Access-Control-Allow-Origin`, and new agents
  defaulting to `danger-full-access` with approval policy `never`.
- **F-02** (*Deferred*): raw local-image path serving remains open.
- **F-10** (*Partial*) and **F-16** (*Open*): restore drills and CI/release gates.
- The audit itself adds: "The user explicitly deferred security work; F-01, F-02, and F-11 therefore remain open and
  must not be mistaken for accepted production security posture."

Those are scope decisions by CodexLoom's author for a local-first, single-owner tool, documented candidly. Guildhouse
takes the opposite default posture because we want the same binary to be defensible on a shared workstation or a
small server:

- **Bind** `127.0.0.1:8787` by default; non-loopback requires `GUILDHOUSE_ALLOW_REMOTE=1`.
- **Auth** every `/api/v1/*` route except health with a generated 32-byte token (`Authorization: Bearer`), constant-time
  compare, failed-attempt rate limit. The token lives in `<data>/token` with mode `0600`.
- **Browser boundary**: no CORS headers at all; state-changing requests with a foreign `Origin` get `403`; strict CSP,
  `X-Frame-Options: DENY`, `nosniff`; no raw HTML rendering of model output.
- **Execution boundary**: an allowlisted read-only tool set. No shell, no network, no workspace writes. `read_file`
  walks path components with `O_NOFOLLOW`, so a symlink anywhere below the workspace root is refused. `search_text`
  skips sensitive files entirely. Sensitive reads require a human approval (single-use capability).
- **Artifacts** are served by id; `/raw` always has `Content-Disposition: attachment`.
- **Crash-safe money**: a model call in flight when the process dies becomes `outcome_unknown`; its worst-case
  reservation is charged, and the run fails honestly instead of silently re-dispatching a call that may already have
  been billed.

`guild prove` scenarios `path_jail`, `approval_gate`, `scope_depth_inheritance` and `api_auth_and_artifacts` exercise
these properties end to end. The threat model and residual risks are in [security.md](security.md).

## 5. Durability, crash semantics and inspection

CodexLoom uses JSON/NDJSON file ledgers (its handbook documents the data directory layout and file-based stores).
Guildhouse uses SQLite in WAL mode with one logical writer:

- state changes and their events commit in the same short transaction;
- per-session `session_seq` and per-run `run_seq` have `UNIQUE` constraints and are allocated inside the write
  transaction, so subscribers never see gaps (proved in `audit_chain_and_seq`);
- claiming a run bumps `attempt`; every subsequent write is fenced on it;
- approvals, artifacts, delegated children and messages are idempotent on `(run, tool_call)` keys;
- `waiting_approval` / `waiting_children` are durable states; a restart only requeues `running` runs and resumes them
  from their last checkpoint (`crash_recovery`).

Guildhouse does **not** claim multi-node scale in v0.2: a data directory is owned by one process (file lock), and the
scheduler prefers correctness under crashes over horizontal throughput. CodexLoom's roadmap and ours will both need
more than a local ledger for HA; we chose to make single-node semantics fully explicit first.

## 6. History search

CodexLoom issue #91 ("Agent History Recall v1") is an open backlog item for keyword search over a target agent's
rollout history. Guildhouse v0.2 indexes messages, final reports, artifact text and Topics into an FTS5 table using
the `trigram` tokenizer, with a `LIKE` fallback for 1–2 character queries so common two-character Chinese words work
(`search_cjk_english`). Filters: agent, kind. Snippets are returned with the matching span marked.

This is not semantic search and does not index raw tool transcripts; those remain explicit non-goals/roadmap.

## 7. Cost and receipts

Guildhouse treats money and provenance as first-class runtime concerns:

- `budget_trees` holds one `cap_usd` per task tree. Admission is an atomic conditional `UPDATE`:
  `spent + reserved + worst_case ≤ cap`. After a call, the reservation is released and actual usage is charged.
  Over-reservation never crashes a run; **overspend** sets `stop_flag` and halts the tree (`budget_hard_stop`).
- Real models require an explicit price in `guildhouse.toml`; Guildhouse refuses to call unpriced models, so a budget
  can never be silently bypassed by an unknown model.
- `usage_ledger` records every call (tokens, cost, provider, model, and `source='actual' | 'unknown_estimate'`).
- `audit_log` is append-only (SQLite triggers reject UPDATE and DELETE) and hash-chained from a genesis hash.
  `guild audit verify` recomputes every link; `audit_chain_and_seq` tampers with a copy and shows detection at seq 1.

## 8. What CodexLoom still does better today

Honesty matters more than a table:

| CodexLoom strength | Guildhouse v0.2 | Plan |
|---|---|---|
| Runs on Codex: shares your Codex login, sandbox and coding tools inside each thread | Own governed loop with read-only tools; no code execution | opt-in sandboxed write tools later |
| Native Parall adapter (plus Feishu / Slack) | Slack, Feishu/Lark, signed webhook bridge, mock simulator; Feishu encrypted events not implemented | Parall adapter if it has an open API; encrypted Feishu events |
| Codex Desktop / Mobile continuity on one thread | absent (own WebUI/CLI/API/MCP) | provider-agnostic; optional bridges later |
| Backup/restore tooling, mature UI, owner guide, community, 394★ | UI now covers the full surface (12 routes) but is still new; no restore drill yet | iterate; backup/restore drill on the roadmap |
| First-mover ecosystem and mindshare | brand new, MITNC-licensed, 25-finding review published | grow honestly |

If your need is "let colleagues chat with a long-lived Codex thread on Feishu today, with Codex's full coding
sandbox", CodexLoom is still the better fit. If your need is "an agent organization whose work is bounded, budgeted,
provable and crash-safe — with topics, schedules, triggers and governed channels included", Guildhouse v0.2 is
built for that.

## 9. Verify it yourself

```sh
git clone https://github.com/yan5xu/codexloom.git && cd codexloom && git checkout 332d4a8
# read LICENSE, README.md, docs/handbook.md, docs/technical-debt-audit.md

git clone https://github.com/kabishou11/guildhouse.git && cd guildhouse
make install && make web && uv run guild prove
uv run pytest -q
```
