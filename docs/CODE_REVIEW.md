# Code review — v0.1.0 hardening

Review date: **2026-12-21**, against commit `2d713a0` (v0.1.0) with a follow-up pass against `87f1f38` (after the
first hardening PR). Scope: backend runtime, budget/ledger accounting, policy/jail, HTTP API and SSE, CLI, MCP server,
WebUI and packaging. Method: independent read-only review passes (security/concurrency/accounting and
API/frontend/data/packaging) followed by a second adversarial security pass, maintainer triage and reproduction of
every finding before fixing. Every finding listed as fixed below has a regression test in `tests/test_review_fixes.py` or an updated
existing test; `uv run pytest -q` and `uv run guild prove` are the gate.

Nothing in this document is a claim that v0.1.0 was production-grade: it was the first public release, and this pass
was the first adversarial look at it. Remaining limitations are listed at the end.

## Summary

| ID | Severity | Area | Finding | Status |
|---|---|---|---|---|
| R-01 | High | Security / privacy | Approved sensitive-file content crossed the approval boundary into the **parent** agent's context through delegated child reports and injection-flag excerpts | Fixed |
| R-02 | High | Durability | A normal Ctrl+C during an in-flight model call cancelled the executor and forced `outcome_unknown` + worst-case charge on next start | Fixed (graceful drain) |
| R-03 | Medium | Accounting | A second `settle_prepared_as_unknown` call (cancel/cleanup race) double-charged `runs.cost_usd` | Fixed |
| R-04 | Medium | Accounting | Missing `llm_calls` row zeroed `runs.reserved_usd` without releasing `budget_trees.reserved_usd` | Fixed |
| R-05 | Medium | Accounting | OpenAI `prompt_tokens` includes cached tokens; the engine billed them again at the cache price | Fixed |
| R-06 | Medium | Validation | `NaN` budgets passed range checks and crashed SQLite (`NOT NULL`) as HTTP 500; charter budgets accepted non-finite floats | Fixed |
| R-07 | Medium | Runtime | Pausing an agent did not stop already-queued root or child runs from starting | Fixed |
| R-08 | Medium | API / CLI / MCP | `agent_id` filters documented as accepting agent names silently matched nothing | Fixed |
| R-09 | Medium | UI / authority | Pressing Enter in the approval note field immediately approved a sensitive read | Fixed |
| R-10 | Medium | Lifecycle | No schema version check or migration path; newer/partial databases were opened silently | Fixed (version guard + migration runner) |
| R-11 | Medium | MCP | `guildhouse_assign` polled until `wait_seconds` even when the run was already waiting for a human; missing extra produced a raw traceback | Fixed |
| R-12 | Low | Runtime | A `waiting_children` parent whose delegate item lacked a child id could stay stuck | Fixed |
| R-13 | Low | Tools | `read_file` with `start_line` past EOF returned an empty success; `end_line < start_line` was clamped silently | Fixed |
| R-14 | Low | Overview | "Today" spend showed the latest day with usage instead of today (UTC) | Fixed |
| R-15 | Low | API / UI | `GET /runs/{id}` returned the first 2000 events, dropping the most recent ones for long sessions | Fixed (tail + truncation flag) |
| R-16 | Low | API | `{"body": null}` became the literal string `"None"` | Fixed |
| R-17 | Low | CLI | `approvals deny` printed "Denyd"; `prove --only bogus` ran 0 scenarios and exited 0 | Fixed |
| R-18 | Low | Lifecycle | Token/config writes were in-place (not atomic); concurrent first starts could race tokens | Fixed |
| R-19 | Low | Auth | Failed-login limiter map grew without bound | Fixed |
| R-20 | Info | Portability | POSIX-only (`dir_fd`, `O_NOFOLLOW`, `fcntl`); Windows is unsupported | Documented |
| R-21 | High | Budget isolation | Allowlisted cycles / self-messaging could spawn unbounded sessions, each with a fresh full charter cap (366 sessions in 1.2 s in a mock reproduction) | Fixed (self-message ban + chain hops/message limits + inbound session cap) |
| R-22 | High | Availability | Filesystem tools and model-supplied regexes ran synchronously inside the SQLite write transaction on the event loop; catastrophic regex / large scans froze the control plane and cancel/approval paths | Fixed (worker-thread pre-execution outside the tx, `regex` per-line timeout, scan time/byte budget) |
| R-23 | Medium | Fairness | Fixed `LIMIT 20` / `LIMIT 200` scheduler batches could be filled by paused recipients/agents, starving later work indefinitely | Fixed (eligibility filtered in SQL + keyset pagination; orphaned children cancelled explicitly) |
| R-24 | Low | Sensitive paths | A file literally named `secrets` / `.secrets` / `credentials`, or files inside a `.env/` directory, were not treated as sensitive | Fixed (all path components checked) |
| R-25 | Low | Lifecycle | First-start token creation could still race: a second process seeing an empty file replaced it, desynchronising processes | Fixed (wait for non-empty, never overwrite; clean failure if stuck empty) |

## Details

### R-01 — Sensitive content crossed the delegation boundary (High)

**Reproduction.** A parent delegates a sensitive-file audit to a child. The owner approves the child's `read_file`.
The child's evidence rows (raw excerpt, e.g. `API_KEY=sk-…`) and scanner-flag excerpts were embedded in the child
report wrapped as a tool result for the parent — so the parent model, which was never approved to read that file,
received the secret value. `docs/security.md` promises "report key names only" at the prompt level, but the engine
was bypassing its own boundary.

**Fix.**
- `ledger.child_evidence` replaces excerpts for sensitive paths with a fixed redaction marker; path, line range and
  SHA-256 stay so the parent can still judge provenance.
- `runtime._process_regular_tool` redacts scanner flag excerpts when the tool call was a sensitive `read_file`, so
  injection snippets cannot quote secret values into `runs.flags` (which propagate to parents).
- The owner-facing Evidence panel still shows the real excerpt for the approved child run (the owner authorised it);
  the parent's tool result and the UI flags do not.
- Regression test: `test_child_report_redacts_sensitive_evidence_and_flags`.

**Residual.** Once a model is approved to read a sensitive file, that model can still echo values in its own summary
or artifact; prompts instruct it not to. Reports to parents are now engine-redacted, model summaries are not
rewritten.

### R-02 — Graceful shutdown burned active runs (High)

**Reproduction.** Start a run whose provider call takes a second; stop the runtime (Ctrl+C). `Runtime.stop()`
cancelled the executor task and left the run `running` with `pending_call_id` and the reservation held. The next
start reset it to `queued`, found the prepared call and finalised it as `failed/outcome_unknown`, charging the full
worst-case reservation.

**Fix.** `Runtime.stop(drain_s)` now sets a draining flag so the reconciler starts no new work and joins no new
children, then waits up to `drain_s` for active executors to finish their current step (typically reaching
`completed` or a suspension point). Only after the grace period are remaining tasks cancelled and left to honest
crash recovery. `GUILDHOUSE_DRAIN_SECONDS` configures it; `guild serve` / `guild demo` default to 10 s, while direct
`Runtime` users (tests, `prove`) default to 0. Tests: `test_graceful_stop_drains_active_run`,
`test_drain_timeout_falls_back_to_crash_recovery`.

### R-03 / R-04 — Ambiguous-call settlement (Medium)

- `settle_prepared_as_unknown` only charges when `llm_calls.status == 'prepared'`. A second call for a row already
  marked `outcome_unknown` clears the pointer and returns `already_unknown` without touching `runs.cost_usd` or the
  budget tree. Test: `test_settle_prepared_as_unknown_is_idempotent_after_recovery`.
- The missing-call branch now releases the orphaned `runs.reserved_usd` from `budget_trees` before clearing the run.

### R-05 — OpenAI cached tokens were double-charged (Medium)

OpenAI's `usage.prompt_tokens` includes cached tokens. The engine's cost formula is
`uncached_input × input_price + completion × output_price + cache_read × cache_read_price`, so leaving cached tokens
inside `prompt_tokens` billed them twice and drained budgets early. The OpenAI adapter now normalizes
`prompt_tokens = max(0, prompt_tokens - cached_tokens)`. Anthropic already reports non-cached `input_tokens`
separately. Docs updated in `docs/providers.md`.

### R-06 — Non-finite budgets (Medium)

`float("nan")` compares false against both `<= 0` and `> cap`, slipped through `assign`, and was bound by SQLite as
`NULL`, tripping `NOT NULL` as an unhandled 500. All budget entry points now require finite numbers
(`math.isfinite`), and `BudgetPolicy` uses `allow_inf_nan=False`. Test: `test_nan_and_inf_budgets_are_rejected_cleanly`
(service + HTTP 400 + charter schema).

### R-07 — Pause did not gate the scheduler (Medium)

`_start_eligible` ignored `agents.status`. Pausing an agent now stops queued **root and delegated** runs for that
agent from starting (they remain durable in `queued`); runs already executing finish under their pinned charter.
Resuming makes them eligible again. Test: `test_paused_agent_blocks_queued_runs_until_resumed`.

### R-08 — Agent filters by name (Medium)

`guild search --agent chief`, `guild run ls --agent chief` and MCP `guildhouse_search(agent="chief")` passed a name
where the service compared `agent_id`. `list_runs` and `search` now resolve an id **or** name to the agent id;
unknown references match nothing. Test: `test_agent_filters_accept_names_and_ids`.

### R-09 — Enter-to-approve on the approval note (Medium)

The optional note input had an `onKeyDown` handler that approved on Enter. Removed: approval and denial require an
explicit button click. (Approvals are authority boundaries; a stray Return while typing a note must not grant access.)

### R-10 — Schema versioning (Medium)

`Database` now reads `PRAGMA user_version`:
- `0` with no tables → fresh database, apply `schema.sql`, set the current version;
- `0` with existing tables → refuse (partial/unknown database);
- older → apply registered migrations step by step (`migrations.py`), then the idempotent schema safety net;
- newer than the code → raise `SchemaVersionError` instead of silently running mismatched SQL.
Test: `test_schema_version_guard`. This is the foundation for the v0.2 feature migrations.

### R-11 — MCP behaviour (Medium)

`guildhouse_assign` breaks out of its polling loop as soon as the run is `waiting_approval` with a pending approval
and returns the pending list, instead of blocking until `wait_seconds`. The MCP SDK import is wrapped so a missing
`guildhouse[mcp]` extra yields an install hint instead of a traceback. Test:
`test_mcp_assign_returns_promptly_when_waiting_for_approval`.

### R-12 — Reconciler join robustness (Low)

If a `waiting_children` parent has a delegate pending item without `child_run_id` (legacy/partial state), the join
reconciler used to wait forever. It now hands the run back to an executor (`queued`, reason `pending_delegations`)
which materialises missing children idempotently on `(parent_run_id, tool_call_id)`.

### R-13..R-20 — Smaller fixes

- `read_file` raises explicit errors for `start_line > total_lines` and `end_line < start_line`; tests in
  `test_read_file_line_range_errors`.
- Today's spend is computed from `usage_ledger` for the current UTC date in `Service.stats()`
  (`spend_today_usd`); the Overview uses it directly (`usage_today` was removed from `/api/v1/overview`).
- Run/session detail returns the **newest** 2000 events (`tail_session_events`) plus `events_truncated` /
  `events_total`; the timeline header shows "latest N of M events" when truncated. Full history remains in the
  `events` table and SSE replay.
- HTTP message creation validates types (`to`, `body`, `subject`, `reply_to`); nulls no longer become `"None"`.
  Approval decisions validate `decision`/`reason` types too.
- CLI: deny prints "Denied"; `prove --only` rejects unknown scenario names with exit 1.
- `atomic_write_private` writes temp file + `fsync` + `os.replace`; `ensure_token` uses `O_CREAT | O_EXCL` so racing
  first starts agree on one token.
- `LoginLimiter` prunes stale entries when the failure map grows past 4096 clients.
- Platforms: path jail and data-dir lock rely on POSIX `dir_fd`, `O_NOFOLLOW`, `fcntl`; Windows is not supported.

## Second pass (security & concurrency, reviewed at `87f1f38`)

### R-21 — Unbounded agent↔agent message loop escaped budget isolation (High)

**Reproduction.** `messaging.allow` allowed carrying the agent's own name, and nothing bounded cycles between two
agents. Each dispatched message creates a new root run, session and `budget_trees` row with the recipient's full
charter cap — an allowlisted self-loop produced 366 sessions and 730 model calls in 1.2 s on the mock provider. A
prompt-injected agent could trigger this with ordinary allowlisted tool calls, bypassing every per-tree budget.

**Fix (defence in depth).**
1. **Self-messaging is rejected at charter validation** (mirrors the existing self-delegation ban) and re-checked in
   the runtime.
2. **Message chains are tracked.** Messages sent by agents carry `source_run_id`, `chain_id` and `chain_hop`; sessions
   inherit `chain_id` / `chain_hop`. A human assignment starts a chain at hop 0.
3. **Chain limits** live in `messaging`: `max_hops` (default 2, max 5), `max_chain_messages` (default 4, max 20). The
   `send_message` tool is refused with `policy_denied` once forwarding would exceed either limit — the model is told
   to finish and summarise instead of forwarding further.
4. **Inbound session cap**: sessions created from agent messages are capped at
   `min(recipient charter cap, messaging.inbound_budget_usd)` (default `$0.25`), so even a chain of the maximum
   length has a bounded worst-case spend (default ≤ 4 × $0.25 per chain plus the human root tree).
5. Self-addressing is blocked even if old data contains a stale allowlist entry.

Tests: `test_self_messaging_is_rejected_at_charter_validation`, `test_message_chain_hop_and_count_limits`,
`test_message_chain_count_limit`. Limits are editable in the charter form (shown when messaging is enabled) and
documented in `docs/team-and-topics.md`.

### R-22 — Tool I/O and regexes blocked the event loop and write lock (High)

**Reproduction.** `_step_tools` opened `db.write()` and executed `read_file` / `search_text` / `list_files`
synchronously on the asyncio loop. A model-supplied regex such as `(a+)+$` or `(a|aa)+$` against a short line
backtracked for minutes; even non-regex search over 4,000 × 512 KB files held the single writer lock. API, SSE,
cancel, approvals and the reconciler all stalled, and wall-time limits (checked only between turns) could not bound
it.

**Fix.**
- Read-only filesystem tools are now **pre-computed in worker threads (`asyncio.to_thread`, 10 s wall timeout)** before
  the write phase, from a read-only snapshot: args validated, scope/approval checked, then executed outside any
  transaction and off the event loop. The write phase re-validates the run's status/attempt guard and commits the
  results, evidence and events atomically; if the run was cancelled while the read was in flight, results are
  discarded. Approvals still create/suspend in the write phase exactly as before.
- Regex search uses the third-party `regex` engine with a **50 ms per-line timeout** (a timeout returns a
  `policy_denied` error telling the model to simplify the pattern) plus overall **2 s / 32 MB** scan budgets. Literal
  search is escaped and non-backtracking.
- Test: `test_catastrophic_regex_is_bounded` (fails fast on `(a|aa)+$`), and
  `test_read_tools_run_off_the_event_loop_and_outside_write_tx`, which holds a deliberately slow read for 350 ms and
  asserts that acquiring the SQLite write lock and an event-loop tick each take < 150 ms.

Residual: `write_artifact` validation/indexing remains in the write phase (contents capped at 256 KB, no external I/O).

### R-23 — Scheduler head-of-line starvation (Medium)

`_dispatch_messages` selected `LIMIT 20` queued messages without filtering paused recipients; `_start_eligible`
selected `LIMIT 200` queued runs and filtered paused agents / busy roots in Python. Twenty messages for a paused
agent could hide every later message, and 200 parked runs could hide all newer runs.

**Fix.** Paused agents, busy root runs and dead parents are excluded **in SQL**; `_start_eligible` walks eligible rows
with keyset pagination (`created_at, id`) until the worker capacity is filled or the queue is exhausted; orphaned
children of finished parents are cancelled explicitly in reconcile. Tests:
`test_scheduler_does_not_starve_behind_paused_messages_or_runs` (25 parked messages + 205 parked runs).

### R-24 — Sensitive-path predicate gaps (Low)

`secrets/` was only checked on directory components, so a file literally named `secrets`, `.secrets` or `credentials`
(or files inside `.env/`) were readable without approval and searchable. `is_sensitive_path` now checks **every**
component (including the basename) against sensitive directory names and `.env*` directory prefixes. Tests:
`test_sensitive_predicate_covers_all_components`, `test_search_skips_file_literally_named_secrets`.
Residual: the list remains pattern-based and fixed in code; a project-specific sensitive naming scheme still needs
to live outside the workspace or be added in a fork (tracked for configurable policy).

### R-25 — First-start token race (Low)

After the first hardening pass (`O_CREAT | O_EXCL`), a second process could still observe an empty file created but
not yet written by the first process, replace it, and leave the two processes with different tokens. `ensure_token`
now waits briefly for a concurrent writer to finish (25 × 20 ms), never overwrites an existing token, and fails with
an actionable error if the file stays empty. Tests: `test_token_file_race_does_not_replace_concurrent_writer`,
`test_token_file_stuck_empty_fails_cleanly`.

## Remaining limitations (accepted for v0.1.x / tracked for v0.2)

- **Events are not paginated in the UI** beyond the newest 2000; older events are only reachable via the API/SSE cursor
  or the database. Retention/compaction is roadmap work.
- **Provider token estimation is character-based.** Budgets are hard at admission, but a provider misreporting usage
  can only trigger `stop_flag` after the fact.
- **At-least-once outbound semantics** for future channel delivery; in-flight external sends after a crash may
  duplicate (documented when channels land).
- **No multi-tenant isolation**; a single owner token is the whole principal model.
- **Prompt injection is contained, not solved** (see `docs/security.md`).
- **Delegation chain allowlists are per-charter**: a child may delegate to roles in its own charter (bounded by
  `session.max_depth` and its own tools/budget), not only roles named in the root charter. This is intentional and
  documented in `docs/delegation.md`.
- **Message chains are bounded, not free**: default limits are 2 hops / 4 agent messages / $0.25 inbound cap per
  session. Workflows that legitimately need longer asynchronous agent-to-agent exchanges must raise the charter's
  messaging limits deliberately (hard ceilings 5 hops / 20 messages / $50).
- **Regex scanning is time-boxed per line** (50 ms) and per search (2 s / 32 MB); pathological but sub-timeout patterns
  can still be slow, though they can no longer block the event loop or write lock.

## Codex automated review (PRs #1–#24)

GitHub's Codex reviewer commented on the pull requests as they landed. Every finding was re-checked against `main`;
the 18 confirmed issues below are fixed with regression tests in `tests/test_codex_review.py` (PR #25). Two findings
needed no change (see the last two rows).

| ID | PR / site | Finding (severity) | Resolution |
|---|---|---|---|
| C-01 | #2 `topics.py` | Resolved topics could still receive brief/waiting updates; a failed `waiting_on` after a brief change committed anyway (P2) | Mutations on `resolved` (and `archived`) topics are rejected before any write; test asserts the brief stays at v1 |
| C-02 | #2 `org.py` | Cycle check capped at 100 iterations; longer chains could close a cycle (P2) | Walk bounded by a visited set (agent count), not a fixed cap; test with a 102-link chain |
| C-03 | #3 `pyproject.toml` | `hatchling>=1.25` may not support list-form `license-files` (P2) | Build requirement raised to `hatchling>=1.27` |
| C-04 | #4 `runtime.py` | Read-tool worker threads were not bounded when the await timed out; empty-dir trees yield no files so entry limits never fire (P2) | `walk_files` carries a directory cap (20 000) and a deadline; `execute_read_tool(deadline_s)` is passed by the runtime; tests cover deadline + pass-through |
| C-05 | #5 `api.py` | Public webhook endpoint buffered the whole body before the 64 KB check (P1) | `_read_bounded` streams the body (and checks Content-Length first); 413 before buffering; test with 70 KB |
| C-06 | #5 `automations.py` | `last_run_at` kept the first fire's timestamp via `COALESCE` (P2) | Always assigned per occurrence; test fires twice and asserts it advances |
| C-07 | #5 `automations.py` | One-shot GitHub triggers kept firing within a single poll batch (P2) | Loop breaks after the first successful fire; test with two new PRs in one poll |
| C-08 | #5 `automations.py` | A poll landing after the owner disabled the trigger still applied (P2) | `apply_github_poll` returns `{"disabled": true}` without firing; test |
| C-09 | #5 `automations.py` | `github_due` limited to the 20 oldest triggers before the due filter (P2) | Due filter moved into SQL via `json_extract(state.next_poll_at)`; test with 25 not-due + 1 due |
| C-10 | #6 `channels.py` | Slack `thread_ts` received the internal `slack:<channel>:<ts>` id, so replies to root messages failed (P1) | Adapter parses the raw `ts` out of stored ids; test asserts `thread_ts` values |
| C-11 | #6 `api.py` | Channel event endpoint buffered the whole body before the 256 KB check (P2) | Same `_read_bounded` cap; test with 300 KB |
| C-12 | #7 `service.py` | Channel runs re-scanned the wrapped body, so the envelope itself raised false injection flags (P2) | Runs scan the raw inbound text from `inbox_messages`; benign channel messages now carry no flags, real injections still do |
| C-13 | #13 `gateway.py` | A delegated child waiting for approval returned a generic 504 instead of the 409 approval envelope (P2) | `timeout_error` checks `pending_approvals` (child approvals included); test with a delegating lead |
| C-14 | #13 `api.py` | Control characters in `thread_id` were echoed into `X-Guildhouse-Thread` (P2) | Header echo requires printable ASCII (`header_safe`); stored `origin_ref` unchanged; test with `\r` |
| C-15 | #18 `api.py` | `Retry-After` was always 60 s instead of the remaining window (P2) | `KeyRateLimiter.retry_after` reports when the oldest hit expires; tests at unit and API level |
| C-16 | #20 `gateway.py` | A spend allowance above the agent's charter cap became an explicit budget and was rejected by `assign` (P1) | Implicit budgets are clamped to the charter cap for both per-call ceilings and remaining lifetime allowance; test |
| C-17 | #23 `cli.py` | Negative `gateway set` limit values silently cleared the limit (P2) | Rejected with an error (`0` still clears); CLI test |
| C-18 | #24 `providers/base.py` | `chars / 4` fallback undercounted CJK completion tokens (P2) | Wide characters count as ~1 token each in `estimate_usage` (ASCII unchanged); test |
| — | #1 `db.py` | “Unversioned v0.1.0 databases are rejected” | Not reproducible: v0.1.0 already stamped `PRAGMA user_version` (tag shows it), so upgrades migrate 1 → 10 |
| — | #16 `gateway.py` | “Clamp the default budget to the charter cap” | Already fixed by PR #21 while building the Gateway page (same fix, same test) |

## Verification

```sh
uv run ruff check src tests
uv run pytest -q          # 116 tests after the Codex review pass
uv run guild prove        # 18/18 invariants
```
