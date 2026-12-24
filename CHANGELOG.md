# Changelog

All notable changes to Guildhouse are documented here. The format follows Keep a Changelog and SemVer.

## [Unreleased]

### Fixed — Codex automated review findings (PRs #1–#24, see docs/CODE_REVIEW.md C-01..C-18)

- Resolved (not just archived) topics reject brief/waiting/result mutations before any write; org cycle detection is bounded by a visited set instead of 100 iterations; build requires `hatchling>=1.27` for PEP 639 `license-files`.
- Public ingress bodies are size-capped while streaming (`_read_bounded` on webhooks and channel events) instead of buffering first; schedules update `last_run_at` on every occurrence; one-shot GitHub triggers stop after the first fire in a poll, polls landing after a disable apply nothing, and due triggers are filtered in SQL before the LIMIT.
- Slack replies use the parent message's raw `ts` (internal `slack:<channel>:<ts>` ids are parsed); channel runs scan the raw inbound text for injection flags (no more false flags from the untrusted envelope itself); read-tool workers carry a traversal deadline + directory cap so threads stop even when their await is cancelled first.
- Gateway: child approvals surface as the documented 409 at the deadline; `X-Guildhouse-Thread` only echoes header-safe printable ASCII; `Retry-After` reports the remaining rate-limit window; implicit budgets clamp to the agent's charter cap for both key ceilings and remaining lifetime allowance; `guild gateway set` rejects negative limits (0 still clears); the streaming usage fallback counts wide (CJK) characters as ~1 token each.
- New `tests/test_codex_review.py` (20 tests); two findings needed no change (v0.1.0 already stamped `user_version`; the charter-cap clamp landed in #21).

### Added — gateway ingress: harness-independent persistent subagents as a model endpoint

- `POST /v1/messages` — Anthropic Messages-compatible ingress: `model="agent:<name>"` turns a request into a durable gateway-origin message + governed root run (same charter, budgets, approvals, audit and crash semantics as `assign`), returning the run's final summary as an assistant message (non-streaming) or an Anthropic SSE event sequence (`stream: true`).
- `GET /v1/models` lists every agent as `agent:<name>`; `GET /v1/gateway/runs/{run_id}` returns structured status, summary, pending approvals, artifacts and session usage for polling after an approval-gated `409 guildhouse_waiting_approval` or a `504 guildhouse_timeout`.
- Owner-token auth via `Authorization: Bearer` or `x-api-key` (shared failed-attempt limiter); caller `system` prompts and `tools` are ignored by design (charter is the system prompt; only governed read-only tools exist).
- `metadata.thread_id` / `X-Guildhouse-Thread` recorded as message `origin_ref` (correlation, not cross-call memory); `metadata.guildhouse.{caller, budget_usd, wait_seconds}` tune label, per-run cap and wait budget (`GUILDHOUSE_GATEWAY_WAIT_S`, default 120 s, 0–600).
- **Thread memory (schema v6)**: `metadata.thread_id` / `X-Guildhouse-Thread` now gives a durable per-`(agent, thread_id)` transcript in `gateway_threads`. Earlier exchanges are injected into later calls as an untrusted-wrapped `gateway-thread-memory` envelope (bounded to the last 6 turns / 6000 chars, skipped when the current request leaves no room); the clean request is parked atomically with the assignment and the exchange is recorded at root-run finalisation, so approval-gated and queued runs are remembered too. Failed/cancelled runs are dropped; memory is isolated per agent and thread.
- **OpenAI-compatible ingress**: `POST /v1/chat/completions` exposes the same persistent subagents in the OpenAI Chat Completions shape (non-streaming `chat.completion` and `chat.completion.chunk` SSE ending with `[DONE]`, OpenAI error envelope, `user` → caller label, `system`/`developer` ignored, assistant `tool_calls` and `tool` turns flattened). `GET /v1/models` now carries both Anthropic and OpenAI model fields.
- **Scoped gateway keys (schema v7)**: `gateway_keys` (`ghk_…` secrets stored as SHA-256 only) accepted **only** on `/v1/*`, with `allowed_agents` (filters `/v1/models`, blocks other agents and their run snapshots with `403 permission_error`), `max_budget_usd` (per-call ceiling/default), `max_wait_s` (clamps wait incl. defaults), `enabled` pause/resume, `last_used_at`, and `gateway_key.*` audit entries. The verified key name overrides self-declared caller labels and becomes the audit actor (`gateway:<name>`); thread memory is namespaced per key (`<key>:<thread_id>`). Owner-only management API (`/api/v1/gateway/keys`) and `guild gateway keys|new|pause|resume|rm`.
- **Key rate limits & call counters (schema v8)**: `gateway_keys.rate_limit_rpm` (1–600) enforces a per-key sliding 60 s window on `POST /v1/messages` and `POST /v1/chat/completions` (`429 rate_limit_error`, `Retry-After: 60`, rejected before any run is created; in-process best-effort); `calls_total` counts successfully submitted model calls, surfaced by the management API and `guild gateway keys`; `--rate-limit` on `guild gateway new`.
- **Gateway call log & per-key spend (schema v9)**: `gateway_calls` records every submitted model call (scoped key or owner token; key-name snapshot, caller, agent, run/session ids, thread, time — metadata only), written inside the assignment transaction; `GET /api/v1/gateway/calls?key=&limit=` (owner) and `guild gateway calls [--key] [--limit]`; `gateway_keys` payloads gain `spend_usd` (tree cost of the key's calls) computed from the call log; history survives key deletion (`key_id` null, `key_name` kept).
- **Cumulative spend ceiling (schema v10)**: `gateway_keys.max_spend_usd` caps total tree cost across a key's calls (from the `gateway_calls` ledger): once `spend_usd` reaches the ceiling new calls return `403 permission_error` before any run or log row is created; below it the per-call budget is clamped to the remaining allowance so runs cannot be admitted past the ceiling; `--max-spend` on `guild gateway new`, `spend / limit` column in `guild gateway keys`; raise/clear the ceiling or create a new key to continue.
- **Gateway WebUI page**: new `/gateway` page (nav “Gateway”) to create scoped keys (agent toggles, per-call/lifetime/wait/rate limits), reveal the one-time secret, pause/resume/delete keys, read the quick-test endpoints snippet, and browse/filter the live call log with run status and tree cost. Screenshot added to READMEs.
- Fix gateway key per-call ceiling above the agent's charter cap: the default budget is now clamped to the charter cap instead of being passed to `assign` and rejected.
- **Thread memory inspection & forget**: owner-only `GET /api/v1/gateway/threads?agent=&limit=` (metadata only: thread key, agent, exchanges, chars, pending, timestamps — never transcript text) and `DELETE /api/v1/gateway/threads/{id}` (forgets immediately, audited as `gateway_thread.deleted`, pending runs finish without recording a turn); CLI `guild gateway threads [--agent]` / `gateway thread-rm`; Gateway WebUI page gains a “Thread memory” section with forget buttons. Scoped keys cannot access these routes.
- **Gateway key editing**: the Gateway page gains an **Edit** form per key (agent toggles + per-call/lifetime/wait/rate limits, prefilled, validated, saved via PATCH) and the CLI gains `guild gateway set KEY --agent … [--all-agents] [--max-budget N] [--max-spend N] [--max-wait N] [--rate-limit N]` (pass `0` to clear a numeric limit); `screenshot-gateway.png` recaptured.
- **Provider streaming + token-level timeline**: `complete_stream(on_text)` on every adapter — OpenAI Chat Completions SSE (`stream_options.include_usage`), Anthropic Messages SSE (message_start/content_block_delta/input_json_delta/message_delta usage) and mock (deterministic 24-char chunks); per-provider `stream = false` opts out to a single non-streaming call; streams without usage chunks settle budgets on the engine's conservative estimate; mid-stream errors fail the run honestly. Gateway-origin runs emit throttled `llm.delta` events (fenced on status/attempt) so the WebUI run timeline shows tokens live, coalesced into one “streamed N chunks” row per turn; other origins stay quiet, so all 18 prove invariants are unchanged.
- Fix thread-memory composition silently skipping short exchanges (< 100 chars).
- **Anthropic SDK / Claude Code compatibility**: `POST /v1/messages/count_tokens` returns a conservative input token estimate (string or array `system`, caller `tools` included — no run created) and `GET /v1/models/{id}` returns single model detail; scoped keys see only allowed agents on both.
- **Gateway run cancellation**: `POST /v1/gateway/runs/{run_id}/cancel` with optional `{"reason": ...}` — scoped keys can cancel runs of their allowed agents, the owner token anything; response carries `cancelled_ids` and post-cancel `run_status`; audit actor is `gateway:<key>` for scoped keys. Already-terminal runs are a 200 no-op.
- New `gateway.py`, `gateway_keys.py`, `migrations/v6.sql`–`v10.sql`, docs/gateway.md, `web/src/pages/Gateway.tsx`; 25 new tests since 0.2.0 (120 total).

## [0.2.0] — 2026-12-21

Second public release. CodexLoom-parity organisation layer — teams, topics, schedules, triggers and external
channels — on top of a hardened core, relicensed to MITNC-1.0. Schema v5 (auto-migrates from v1); 75 pytest
tests; 18 deterministic `guild prove` invariants.

### Added — governed channels (schema v5)

- Connections (`mock`, `slack`, `feishu`, signed `webhook` bridge) with env-var-only secret configuration; agent addresses; conversation candidates never authorise anything; memberships start paused with purpose/role/guidance, trigger/reply/outbound policies, trust domain and versioning.
- Inbound pipeline: provider verification (Slack v0 signature + timestamp, Feishu verification token, generic HMAC) → deduped inbox → active membership & trigger policy → context-injected, untrusted-wrapped durable message → normal root run. Inbound channel text is scanned for injection patterns and flagged on the run.
- Outbound pipeline: final-answer-only replies queued to outbox when policy allows; leased worker (60 s lease, owner fencing), 3 attempts with exponential backoff, manual retry, proactive sends only with `outbound_policy=proactive`.
- Provider adapters with MockTransport-tested HTTP: Slack Events API + `chat.postMessage`, Feishu event subscription + tenant token + message reply, generic signed webhook bridge, offline mock simulator.
- REST API, **Channels** WebUI page (new-channel form, memberships + candidate prefill, address book, simulator, live inbox/outbox with retry), docs/channels.md, 5 new tests (75 total).

### Added — schedules & triggers (schema v4)

- Schedules: cron + IANA timezone, optional per-occurrence budget cap, pause/resume/delete, manual run-now; idempotent `occurrence_key = schedule:<id>:<scheduled_at>` messages, missed runs coalesced, crash-safe advance.
- Triggers: HMAC-SHA256 webhook ingress (`POST /api/v1/hooks/{id}`, conditions, delivery-id dedupe, one-shot, 64 KB cap) and polled GitHub PR / workflow-run triggers with first-poll baseline, filters, bounded seen state, error backoff and `GITHUB_TOKEN` env support.
- REST API for schedules/triggers, `guild schedule …` / `guild trigger …` CLI, and the **Automations** WebUI page.
- Schema v4 migration (message origin/occurrence/budget_cap columns, schedules, triggers); 9 new tests (70 total).

### Added — organisation layer: teams, groups & topics (schema v2)

- Reporting lines (`org_relations`: one manager per agent, no cycles) and collaboration groups with responsibilities; audited; Team page with org chart, delegation map and inline editing; `guild team …` CLI.
- Topics: durable coordination records with responsible agent, participants, versioned brief (optimistic `if_version`), `waiting_on`, `result_ready`, archive/reopen, links, contiguous causal activity log, FTS indexing; REST API, CLI, `/topics` and `/topics/:id` UI pages.
- `topic_update` agent tool with engine-enforced permissions (responsible vs participant vs non-member) and optimistic-version conflict errors.
- Schema v2 migration (`migrations/v2.sql`) with automatic upgrade from v1 and a v1 fixture test.

### Fixed — second code-review pass (security & concurrency, R-21..R-25)

- Agent message chains are bounded: self-messaging rejected; `source_run_id/chain_id/chain_hop` tracked; `messaging.max_hops` (2), `max_chain_messages` (4) and `inbound_budget_usd` ($0.25) enforced; schema v3 migration.
- Read-only tools no longer run inside the SQLite write transaction: pre-computed in worker threads (10 s timeout) before the write phase; regex search uses `regex` with 50 ms per-line timeout plus 2 s / 32 MB scan budgets.
- Scheduler fairness: paused recipients/agents and busy roots are filtered in SQL with keyset pagination, so parked work can no longer starve later runs/messages; orphaned children cancelled explicitly.
- Sensitive-path predicate checks every path component (files named `secrets` / `.secrets` / `credentials`, files inside `.env/`).
- Token first-start race hardened: wait briefly for a concurrent writer, never overwrite an existing token, fail cleanly if stuck empty.
- 10 new regression tests (`tests/test_security_round2.py`, 61 total at that point).

### Fixed — first code-review pass (R-01..R-20, see docs/CODE_REVIEW.md)

- Delegated child reports now redact evidence excerpts for sensitive paths and redact injection-flag excerpts from
  sensitive reads, so approved secret values never cross into a parent agent's context.
- Graceful shutdown drains active executors (`GUILDHOUSE_DRAIN_SECONDS`, default 10 s in `serve`/`demo`) instead of
  turning an in-flight model call into `outcome_unknown`.
- Idempotent `outcome_unknown` settlement (no double charge); orphaned reservations released when a call row is missing.
- OpenAI cached tokens are normalised to non-cached input tokens (no double billing).
- Reject NaN/inf budgets with 400/schema errors instead of SQLite 500s.
- Pausing an agent now blocks queued root and delegated runs until resume.
- Agent filters accept ids or names across API, CLI and MCP.
- Approval note field no longer approves on Enter; schema version guard + migration runner; atomic token/config writes.
- MCP `assign` returns immediately on `waiting_approval`; missing optional extra shows an install hint.
- Contracting fixes: read_file line-range errors, newest-2000 event tail + truncation flag, today's spend, typed message
  validation, CLI deny text, `prove --only` validation, bounded login limiter.

### Changed — license

- Repository relicensed from Apache-2.0 to **MITNC-1.0 (MIT + NO CLAUDE)** ([LICENSE](LICENSE), SPDX
  `LicenseRef-MITNC-1.0`, canonical text from https://github.com/the-shop/mitnc). MIT-style terms for everyone except
  Anthropic, PBC and its affiliates. v0.1.0 release artifacts published earlier remain Apache-2.0. Package metadata now
  uses PEP 639 `license = "LicenseRef-MITNC-1.0"` / `license-files = ["LICENSE"]`; READMEs, UI footers, hero and docs
  updated.

### Changed — proofs & docs

- `guild prove` grew from 12 to **18** deterministic scenarios (`topics_versioning`, `message_chain_limits`,
  `schedule_idempotency`, `webhook_trigger_security`, `github_trigger_baseline`, `channel_roundtrip`).
- New guides: `docs/team-and-topics.md`, `docs/automations.md`, `docs/channels.md`; README/README.zh-CN, comparison,
  architecture, security, CLI and MCP docs refreshed for v0.2; WebUI screenshots refreshed.

### Upgrade notes

- Databases at schema v1 upgrade automatically to v5 on first open (additive migrations only; existing data preserved).
- `GUILDHOUSE_DRAIN_SECONDS` defaults to 10 s in `serve`/`demo`; set `0` for immediate stop on shutdown.
- Anthropic/OpenAI usage billing changed for cached-token responses: cached tokens are no longer counted twice.

## [0.1.0] — 2026-12-21

First public release (Apache-2.0): a local-first, self-hosted governed runtime for long-lived AI agent teams.

### Added

- **Agents & charters** — durable identities plus immutable, versioned charters (identity, domain, scope, instructions, model, tool allowlist, delegation policy, messaging allowlist, budget defaults); pause/resume; amend by publishing a new version.
- **Built-in governed loop** — OpenAI-compatible (Chat Completions) and Anthropic Messages adapters, deterministic offline `mock` provider, per-run checkpoints, honest termination reasons.
- **Bounded delegation** — `delegate(role, brief)` with strict brief validation, fresh child contexts, parallel fan-out + all-settled join, role allowlists, depth ≤ 2, dispatch/parallel caps, tool intersection, scope subset, shared tree budget, engine-collected evidence, untrusted nonce envelopes with flag scanning.
- **Read-only tools & path jail** — `list_files`, `read_file`, `search_text`, `write_artifact`, `delegate`, `send_message`; `O_NOFOLLOW` component walk; ignored dirs; sensitive paths require single-use human approvals; search skips sensitive files. No shell, network or workspace-write tools.
- **Durable runtime** — SQLite WAL store, short single-writer transactions, gap-free per-session/per-run event sequences, CAS attempt fencing, suspend/resume without holding coroutines, reconciler-driven joins, `outcome_unknown` semantics for in-flight calls at crash time, monotonic subtree cancellation.
- **Budgets & usage** — per-tree hard cap with atomic worst-case reservation and actual settlement, overage stop flag, 80% warning, per-run charter cap, explicit pricing requirement for real models, usage ledger.
- **Search & audit** — FTS5 trigram index with LIKE fallback for 2-char CJK queries; append-only hash-chained audit log with verify/export and database triggers blocking UPDATE/DELETE.
- **Surfaces** — FastAPI REST + SSE (replay + tail), Typer CLI (`guild`), WebUI (React 19 + Vite + TypeScript + Tailwind v4) with Overview, Agents, Agent file, Runs, Run dossier (tree, live timeline, outcome, budget, artifacts, evidence), Approvals inbox, Ledger and Search; MCP stdio server (optional extra) with five tools and no approval tool.
- **Demo & proofs** — zero-key `guild demo` (three scripted agents, parallel delegation, approval gate, injection flags, `review.md` artifact); `guild prove` with 12 deterministic invariant scenarios; 33 pytest tests including live-server SSE, CLI and MCP.
- **Packaging & ops** — wheel/sdist with bundled UI, multi-stage non-root Dockerfile, docker-compose (loopback publish), Makefile, GitHub Actions CI (tests, prove, build, Docker smoke), security defaults (token auth, loopback bind, same-origin checks, no wildcard CORS, CSP/headers).
- **Docs** — English and Simplified Chinese README, architecture, pinned comparison with CodexLoom, security model, delegation protocol, providers, CLI and MCP guides.

### Known limitations

- Single process per data directory; no multi-node/HA; no multi-tenant auth.
- Provider adapters are non-streaming; token estimation is character-based.
- No Schedules, Triggers, Topics or external channels yet (added in 0.2.0); no event retention/compaction.
