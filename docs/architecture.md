# Architecture

Guildhouse v0.2 is a single-process, local-first control plane. One data directory holds a SQLite database, the
workspace agents may read, an owner token and `guildhouse.toml`. A file lock guarantees only one process owns a data
directory at a time.

```mermaid
flowchart LR
  subgraph Surfaces
    CLI[guild CLI]
    UI[WebUI<br/>React + Vite]
    MCP[MCP stdio server]
  end
  subgraph Server["FastAPI /api/v1"]
    AUTH[Bearer auth · Origin check · security headers]
    REST[REST + SSE]
  end
  subgraph Core
    SVC[Service layer]
    RT[Runtime<br/>reconciler + executors]
    ROUTER[Provider router<br/>mock · openai · anthropic]
    TOOLS[Tool executor<br/>jail → policy → approval → read-only]
  end
  DB[(SQLite WAL)]
  WS[Workspace<br/>read-only]
  LLM[Model endpoints]
  CLI --> AUTH --> REST --> SVC
  UI --> AUTH
  MCP --> AUTH
  SVC --> DB
  RT --> DB
  RT --> ROUTER --> LLM
  RT --> TOOLS --> WS
  TOOLS --> DB
```

| Module | Responsibility |
|---|---|
| `db.py`, `schema.sql` | SQLite connections, schema, short single-writer transactions (`BEGIN IMMEDIATE` + process lock) |
| `service.py` | Agents, charters, messages, root-run creation, approvals, cancellation, queries, search, usage, org |
| `runtime.py` | Reconciler loop, executor state machine, delegation joins, suspend/resume, finalisation, fault points |
| `budget.py` / `ledger.py` | Reservation/settlement math, child reports, ambiguous-call accounting |
| `policy.py` / `jail.py` | Charter & brief validation, scopes, sensitive paths; `O_NOFOLLOW` workspace jail and search |
| `untrusted.py` | Nonce-tagged envelopes, tag escaping, injection flag scanner |
| `providers/` | Normalized messages, OpenAI-compatible and Anthropic adapters (SSE streaming + non-streaming, `stream=false` opt-out), deterministic mock scripts (chunked streaming) |
| `org.py` / `topics.py` | Reporting lines, collaboration groups; versioned Topics with optimistic brief updates and agent-tool permissions |
| `automations.py` | Cron math, idempotent occurrence messages, schedules & triggers CRUD, HMAC webhook verification, condition/template engine, GitHub payload filtering and poll bookkeeping |
| `channels.py` | Channel connections, addresses, candidates, memberships; provider adapters (mock, signed webhook, Slack Events/chat.postMessage, Feishu events/IM); inbox ingest pipeline; outbox lease/retry worker; final-answer handoff |
| `tools.py` | Tool JSON schemas, argument validation, read-only execution, evidence extraction (incl. `topic_update` args) |
| `gateway_keys.py` | Scoped gateway API keys (`ghk_…`): SHA-256 hash storage, allowed-agent / per-call budget / cumulative spend / wait / rate limits, call counter + spend, gateway call log, enable/pause/revoke, `last_used_at`, `gateway_key.*` audit entries |
| `gateway.py` | Model-shaped ingress: Anthropic Messages (`POST /v1/messages`) and OpenAI Chat Completions (`POST /v1/chat/completions`), `GET /v1/models`, `GET /v1/gateway/runs/{id}`: message flattening, gateway-origin durable assignment, thread memory injection, wait/approval polling, error envelopes and SSE response shaping |
| `events.py` / `audit.py` | Gap-free event allocation/formatting (incl. `llm.delta` model-stream chunks for gateway-origin runs); hash-chained audit append/verify/export |
| `api.py` / `security.py` | REST + SSE + `/v1` gateway ingress (Bearer or `x-api-key` owner token), auth, Origin enforcement, headers, rate limiter |
| `cli.py` / `mcp_server.py` | Typer CLI (`agent`, `team`, `topic`, `schedule`, `trigger`, `run`, `approvals`, `msg`, `audit`, `search`, `usage`); MCP stdio server (optional extra) |
| `demo.py` / `prove.py` | Seeded offline demo; 18 invariant scenarios |

## Data model

All timestamps are ISO-8601 UTC strings. IDs are prefixed (`agt_`, `chr_`, `msg_`, `ses_`, `run_`, `llc_`, `apr_`, `art_`).

| Table | Purpose / key columns |
|---|---|
| `agents` | Durable identity: `name` (unique slug), `title`, `status` (`active`/`paused`) |
| `charters` | Immutable versions per agent: `version`, identity/domain/scope, instructions, `model`, `tools`, `delegates`, `messaging`, `budget` (JSON) |
| `messages` | Durable inbox: sender kind, reply_to, subject, body, `status` (`queued`/`running`/`answered`/`failed`/`cancelled`), `run_id` |
| `sessions` | One task tree: title, root agent, `budget_cap_usd`, `max_depth`, `status`, `next_seq` |
| `runs` | Node of the tree: `session_id`, `agent_id`, `charter_id`, `parent_run_id`, `parent_tool_call_id`, `depth`, `kind` (`root`/`delegation`), `status`, `termination_reason`, `goal`, `brief`, `scope_paths`, `tools`, `checkpoint`, `attempt`, `summary`, `error`, `flags`, `cost_usd`, `reserved_usd`, `turns`, `active_ms`. Unique `(parent_run_id, parent_tool_call_id)` |
| `messages` (automation columns) | `origin` (`owner`/`agent`/`schedule`/`trigger`/`channel`), `origin_ref`, `occurrence_key` (unique, partial), `budget_cap_usd`; chain fields `source_run_id`, `chain_id`, `chain_hop` |
| `events` | Append-only stream per session: `session_seq` unique per session, `run_seq` unique per run, `type`, `payload`, `ts` |
| `llm_calls` | One row per model call attempt: `call_index`, `attempt`, `request_hash`, `request_json`, `status` (`prepared`/`completed`/`failed`/`outcome_unknown`), `response_json`, usage, `cost_usd`, `reserved_usd` |
| `approvals` | Durable human requests: `run_id`, `tool_call_id`, `args_hash`, `request`, `status` (`pending`/`approved`/`denied`/`expired`/`cancelled`), decision fields. Partial unique index on pending `(run_id, tool_call_id, args_hash)` |
| `artifacts` | Managed deliverables: `run_id`, `tool_call_id`, `name`, `mime`, `sha256`, `size_bytes`, `content` BLOB. Unique `(run_id, tool_call_id)` |
| `evidence` | Engine-collected excerpts: `run_id`, `path`, line range, excerpt, `excerpt_sha256`, `source_tool` |
| `budget_trees` | One per session: `cap_usd`, `spent_usd`, `reserved_usd`, `stop_flag`, `stop_reason`, `warn_sent` |
| `usage_ledger` | Settled cost per `llm_call_id` (unique): tokens, cost, `source` (`actual` / `unknown_estimate`) |
| `audit_log` | Append-only receipts: `seq`, actor, action, subject, data, `prev_hash`, `hash`; UPDATE/DELETE triggers abort |
| `org_relations` | Reporting lines: `parent_agent_id`, `child_agent_id` (unique child = one manager), timestamps |
| `collaboration_groups`, `group_members` | Named cross-functional groups with per-member `responsibility` |
| `topics` | Coordination records: title/purpose/completion boundary, responsible agent, status, versioned brief columns, `waiting_on`, `result_ready_version`, timestamps |
| `topic_participants`, `topic_links`, `topic_activity` | Topic membership, evidence links, contiguous causal log (`UNIQUE(topic_id, seq)`) |
| `channels` | External connections: `name`, `provider` (`mock`/`slack`/`feishu`/`webhook`), `config` (env-var names only), `status` |
| `channel_addresses`, `channel_candidates` | Agent ↔ external identity mappings; conversations observed without membership (never authorise) |
| `memberships` | Conversation × agent contract: purpose/role/guidance, trigger/reply/outbound policies, trust domain, paused/active, version; unique `(channel, conversation)` |
| `inbox_messages`, `outbox_messages` | Deduped inbound events and leased outbound deliveries (`queued`/`sending`/`sent`/`failed`, attempts, next_attempt_at, external ids) |
| `schedules` | Cron schedules: `cron`, `timezone`, `prompt`, optional `budget_usd`, `enabled`, `next_run_at`, `last_run_at`, `last_message_id` |
| `gateway_keys` | Scoped `ghk_…` keys for `/v1/*` only (schema v7, +`rate_limit_rpm`/`calls_total` in v8, +`max_spend_usd` in v10): `key_hash`, `key_prefix`, `allowed_agents`, `max_budget_usd`, `max_wait_s`, `enabled`, `last_used_at` |
| `gateway_calls` | Gateway call log (schema v9): `key_id` (NULL for owner-token calls; SET NULL on key deletion), `key_name` snapshot, `caller`, `agent_id`, `run_id`, `session_id`, `thread_key`, `created_at` — metadata only, no prompt/response content |
| `gateway_threads` | Per-`(agent, thread_id)` memory for gateway ingress (schema v6): `turns` (bounded user/assistant transcript, ≤ 6 turns / 6000 chars), `pending` (current requests awaiting finalisation), `turn_count` |
| `triggers` | Webhook / GitHub triggers: `kind`, `config`, `secret`, `prompt_template`, `enabled`, `one_shot`, `state` (seen map, poll bookkeeping), `fire_count`, `last_fired_at` |
| `search_fts` | FTS5 virtual table (`trigram`): `kind` (`message`/`report`/`artifact`/`topic`), `ref_id`, `agent_id`, `session_id`, `title`, `body` |

## Run lifecycle

```
                 claim (attempt+1)                 needs approval
  queued ───────────────────────► running ─────────────────────────► waiting_approval
    ▲                               │  │                                 │ decision (CAS)
    │                               │  └── delegates created ──────┐    │
    │                               │                               ▼    ▼
    └───────────── reconciler ◄────┴──────────────────────────── waiting_children
       (all children terminal)
    running ── no tool calls / limit / error / cancel ──► completed | partial | failed | cancelled
```

Terminal statuses: `completed`, `partial`, `failed`, `cancelled`. Termination reasons: `completed`, `max_turns`,
`budget_exhausted`, `max_time`, `outcome_unknown`, `provider_error`, `cancelled`, `internal_error`, `parent_gone`.
A limit hit with some assistant text ends `partial`; without any text it ends `failed` (the reason still explains the
limit). Non-terminal states are always resumable from committed state.

### Checkpoint

`runs.checkpoint` is JSON:

```json
{
  "messages": [
    {"role": "user", "content": "…"},
    {"role": "assistant", "content": "…", "tool_calls": [{"id": "call_0_0", "name": "delegate", "arguments": {}}]},
    {"role": "tool", "tool_call_id": "call_0_0", "name": "delegate", "content": "<untrusted …>", "is_error": false}
  ],
  "pending": [{"id": "call_0_0", "name": "delegate", "args": {}, "result": null, "child_run_id": "run_…"}],
  "turns": 1,
  "pending_call_id": null
}
```

`messages` never contains the system prompt: it is rebuilt on each call from the pinned charter, so charter text is
not duplicated into history. `pending` holds tool calls from the latest assistant turn until every one has a result.
For `delegate` items `result` is filled either by the executor (if the child is already terminal) or by the join
reconciler. When all pending items have results, they are appended as `tool` messages and the loop continues.

## Executor algorithm

1. **Claim.** In a short write transaction: `UPDATE runs SET status='running', attempt=attempt+1 WHERE id=? AND status='queued'`. All later writes pass `AND attempt=?`.
2. **Recover an in-flight call.** If `pending_call_id` is set:
   - `completed` → replay the stored response into the checkpoint (belt-and-braces; normally impossible because settle and checkpoint commit together).
   - `prepared` → charge the reservation conservatively, mark `outcome_unknown`, insert an `unknown_estimate` usage row, finalise `failed/outcome_unknown`.
   - `failed` → release the reservation, finalise `failed/provider_error`.
3. **Model step** (when no pending tool is unresolved):
   - Check active wall time and turn limit; check `budget_trees.stop_flag`.
   - Reject unpriced models, build the system prompt and tool schemas, estimate prompt tokens conservatively.
   - Compute `reserve = estimate(prompt) × input_price + max_output_tokens × output_price`; refuse if the per-run charter cap would be exceeded.
   - Atomic admission: `reserve_tree` (`spent + reserved + reserve ≤ cap`), insert `llm_calls(status='prepared')`, store `pending_call_id` — one transaction.
   - Call the provider **outside any transaction**. Provider error → release reservation, finalise `failed/provider_error`.
   - Settle transaction: release reservation, charge actual, insert usage row, append assistant message and pending tool items (`turns += 1`), append `assistant.message` (+ `budget.warn` at 80%). No tool calls → finalise `completed` in the same transaction.
4. **Tool step** (approved / non-sensitive `list_files`/`read_file`/`search_text` calls are first executed in worker threads with a 10 s timeout, outside any transaction and off the event loop; then every unresolved pending item is processed in order in one short write transaction):
   - `delegate` → validate against charter/session/scope; find-or-create the child by `(parent_run_id, tool_call_id)`; emit `delegation.started` + child `run.created`; if the child is already terminal, resolve it immediately.
   - `send_message` → allowlist + args validation → insert queued message.
   - Regular tools → validate args; if approval is required, find-or-create the approval (`pending` ⇒ unresolved); execute; collect evidence; scan and wrap the output; record result.
   - After the loop: if any approval is pending → `waiting_approval`; else if any delegate is unresolved → `waiting_children`; else append tool messages, clear `pending`, persist, continue to step 3.
5. **Finalise.** Compare-and-set on status (never overwrites terminal), write summary/error, append `run.finished`, audit; for root runs also update the session, answer the source message and record a reply message; index the report and reply in FTS.

The scheduler filters eligibility in SQL (active agent, no busy root, live parent) and pages through queued runs with keyset pagination; paused agents or `max_parallel`-blocked children cannot starve later work behind a fixed `LIMIT`.

The executor holds no asyncio primitive representing a suspended run. `waiting_*` states are plain rows; the
reconciler (every 250 ms, plus wake-ups after commits) is the only thing that turns committed state back into work.

## Crash semantics

| Crash point | Committed state | On restart |
|---|---|---|
| Before claim | `queued` | Reconciler claims it normally |
| After claim, before any model call prepared | `running`, attempt bumped, checkpoint intact | Reset to `queued`; re-executes the model step (nothing was sent) |
| After `llm_calls(prepared)` committed, before/while provider call | `running`, `pending_call_id`, reservation held | Reset to `queued` → executor sees `prepared` → charges reservation as `outcome_unknown`, run fails honestly, **no re-dispatch** |
| After provider returned, before settle commit | Same as above | Same: ambiguous, charged conservatively, not retried |
| After settle commit (assistant turn + pending tools) | `running`, checkpoint has pending tools | Reset to `queued`; resumes at the tool step; the model call is not repeated |
| After tool batch commit | `running`, tool messages appended | Reset to `queued`; proceeds to the next model step |
| While `waiting_approval` | Approval pending, `pending_call_id` null | Stays waiting; a decision requeues it |
| While `waiting_children` | Children rows exist | Reconciler resolves terminal children and requeues the parent |
| After finalise | Terminal | Untouched |

Idempotency keys that make resume safe: artifacts `(run_id, tool_call_id)`, child runs
`(parent_run_id, parent_tool_call_id)`, pending approvals `(run_id, tool_call_id, args_hash)`, usage ledger
`llm_call_id`, event sequences in the same transaction as state. Read-only tools may be re-executed if a crash
happened before their result was committed; they have no side effects.

`Runtime.failpoints` lets `guild prove` and tests inject crashes at `after_llm_prepare`, `after_provider_response`,
`after_llm_settle` and `after_tool_batch` to exercise every row of this table.

## Budget accounting

- One `budget_trees` row per session. `reserve_tree` is a single conditional UPDATE; SQLite's single writer makes it
  exact under concurrent children.
- Prompt tokens are estimated before dispatch: `max(ceil(chars/3), wide_chars) + 24·messages + 128` (CJK counts as one
  token per wide character). Output reserve is the charter's `max_output_tokens`.
- Mock provider usage is deterministic; real provider usage comes from the response (`prompt_tokens`,
  `completion_tokens`, optional cache reads). If actual cost exceeds the reservation the tree gets `stop_flag`
  `provider_overage` and nothing further is admitted.
- A per-run charter cap (`budget.max_cost_usd`) is additionally checked before admission (`run.cost + reserve`).
  The root session cap is `min(requested budget, charter cap)`.
- 80% of the cap emits one `budget.warn` (not blocking). Reaching the cap (or being unable to reserve the next
  worst-case call) ends the current run as `partial/failed budget_exhausted`; other runs in the tree see the stop on
  their next admission check.
- `active_ms` accumulates only while an executor is actually running; time spent waiting for a human or for children
  does not count against `max_wall_s`.

## Approvals as single-use capabilities

An approval is keyed by `(run_id, tool_call_id, args_hash)`. Only a `waiting_approval` run can consume a decision
(`decide_approval` checks the run status and CASes both rows in one transaction); decisions on already-decided,
cancelled or fenced runs raise `409 Conflict`. Cancelling a run expires its pending approvals in the same transaction.
The tool result for a denied read is a normal error tool message containing the owner's note — the model continues
from there.

## Delegation protocol

See [delegation.md](delegation.md) for the full schema. Key engine rules:

- Role must be in the parent charter's `delegates.roles`; the role agent must exist and be active; self-delegation is refused.
- `depth + 1 ≤ session.max_depth` (set from the root charter, hard-capped at 2). The `delegate` tool is removed from child tools once the next level would exceed the limit.
- Child tools = parent run tools ∩ child charter tools (intersection), with `delegate`/`send_message` removed unless the child's own charter and depth allow them. Child scope paths must be a subset of the parent's; empty paths inherit the parent's.
- Dispatches per parent run are capped by `delegates.max_dispatches`; the scheduler limits concurrently running children of one parent to `delegates.max_parallel` (queued siblings wait).
- Child budget shares the root tree cap; the child charter's `max_cost_usd` is a per-run cap. A child report is wrapped as `<untrusted source="delegate:role">`; scanner flags are merged with the child's own flags (deduplicated by pattern).
- Join is all-settled: failed, denied, partial or cancelled children still produce a report (error status) and never erase siblings.

## Events and SSE

`append_event(conn, session_id, type, payload, run_id)` runs inside the state-change transaction: it increments
`sessions.next_seq` with `RETURNING`, computes `max(run_seq)+1` for the run, and inserts. Both sequences are `UNIQUE`;
readers only see committed rows, so no gaps or duplicates are possible.

`GET /api/v1/sessions/{id}/stream?after_seq=N` (or `Last-Event-ID`) polls the table every 250 ms: it first replays
everything with `session_seq > cursor`, then tails; idle connections get a `: ping` comment every 15 s. The WebUI
consumes it with `fetch` streaming (so the bearer header works) and reconnects from the last seen sequence. Events are
not pruned in v0.2; `GET /api/v1/runs/{id}` returns the newest 2000 events plus `events_truncated`/`events_total`
when a session is longer, and older events remain reachable via the SSE cursor.

## Automations

Schedules and triggers share one idempotent primitive: `enqueue_occurrence` inserts a queued `system` message with a
unique `occurrence_key` in the same write transaction as the caller's bookkeeping (advancing `next_run_at`, updating
trigger `state`/`fire_count`). The dispatcher turns it into a root run like any other message. The reconciler calls
`fire_due_schedules()` each tick; GitHub triggers are polled by a separate background poller task that performs HTTP
outside any transaction and applies results (baseline on first poll, fire on new/changed items) in one short write
transaction. Details: [automations.md](automations.md).

## Channels

Inbound provider events are verified by the provider adapter before touching state (Slack v0 signature + timestamp,
Feishu verification token, generic HMAC-SHA256). Verified events are deduped in `inbox_messages`, matched to an active
membership and trigger policy, and turned into a `system`-origin message whose body holds the membership context plus
the external text inside an untrusted envelope. When the root run finalises, `ChannelService.on_root_finalized` (called
inside the finalise transaction) queues a final-answer-only reply in `outbox_messages` when `reply_policy=final_only`
and `outbound_policy != none`. A background outbox loop claims due rows with a 60 s lease, calls the adapter outside
any transaction, fences completion on the lease owner, and retries with exponential backoff up to three attempts.
Details: [channels.md](channels.md).

## Search

`search_fts` is an FTS5 table with `tokenize='trigram'`. Messages, final reports and artifact text are indexed on
creation. Queries of 3+ characters use `MATCH` with the query as a quoted phrase and `snippet(..., 120)`; shorter
queries (common two-character CJK words) fall back to escaped `LIKE` with a manual snippet. Filters: agent id, kind.

## Security architecture

| Boundary | Mechanism |
|---|---|
| Network → server | Loopback bind default; non-loopback requires explicit env opt-in; strong CSP and security headers |
| Client → API | Bearer token (constant-time compare, rate-limited failures); same-origin check for unsafe methods; no CORS |
| Model → tools | Allowlisted tools; Pydantic-validated args; scope check; `O_NOFOLLOW` component walk; read caps; no shell/network |
| Untrusted data → model | Nonce envelope, escaping of envelope/role tags, scanner flags, system-prompt rule |
| Sensitive file → model | Durable human approval, single-use; secrets never indexed by search |
| Sibling runs | Fresh child context, tool/scope narrowing, shared hard budget |
| Artifact → browser | Served by id; raw always `attachment`; markdown rendered without raw HTML |
| State → disk | WAL database and `0600` token; single-process lock; audit append-only triggers |

Threats and residuals: [security.md](security.md).

## Limits of v0.2

- Single process per data directory; no multi-node workers or HA. SQLite WAL on a local disk.
- No provider-side streaming; responses arrive whole, then events are emitted.
- No token counting via provider tokenizers; conservative character-based estimates (mock usage is exact).
- No event pruning/compaction; long-lived installations should archive the database or wait for retention work.
- Model policies are not sandboxed beyond the tool list (the model can only call tools the engine offers).
- Bundled WebUI/JS is a single main bundle; fine for localhost, not tuned for slow networks.
