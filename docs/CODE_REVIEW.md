# Code review — v0.1.0 hardening

Review date: **2026-12-21**, against commit `2d713a0` (v0.1.0). Scope: backend runtime, budget/ledger accounting,
policy/jail, HTTP API and SSE, CLI, MCP server, WebUI and packaging. Method: two independent read-only review passes
(one on security/concurrency/accounting, one on API/frontend/data/packaging) followed by maintainer triage and
reproduction. Every finding listed as fixed below has a regression test in `tests/test_review_fixes.py` or an updated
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

## Verification

```sh
uv run ruff check src tests
uv run pytest -q          # 47 tests after this review
uv run guild prove        # 12/12 invariants
```
