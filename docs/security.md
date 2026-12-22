# Security model

Guildhouse v0.2 is designed for a single owner running it on a workstation or a small private server. This document
states what is defended, how, and what is explicitly **not** claimed. `guild prove` scenarios named below are
executable evidence: run `uv run guild prove`.

## Defaults

| Area | Default |
|---|---|
| Bind address | `127.0.0.1:8787`. Non-loopback binds are refused unless `GUILDHOUSE_ALLOW_REMOTE=1` is set. |
| Auth | Every `/api/v1/*` route except `/api/v1/health` requires `Authorization: Bearer <token>`. Token = 32 random bytes (`secrets.token_urlsafe(32)`), stored in `<data>/token` mode `0600`; can be overridden with `GUILDHOUSE_TOKEN`. Compared with `hmac.compare_digest`. |
| Brute force | 12 failed auth attempts per client IP per 60 s → `429`. |
| Gateway ingress | `POST /v1/messages`, `POST /v1/chat/completions`, `GET /v1/models` and `GET /v1/gateway/runs/{id}` require the same owner token (`Authorization: Bearer` or `x-api-key`); same failed-attempt limiter. Caller-supplied `system` prompts and tool definitions are ignored — runs still use the charter's read-only tools, budgets, approvals and audit. Scoped gateway keys (`ghk_…`, hashed at rest, `/v1/*` only) restrict callers to allowed agents, a per-call budget ceiling, a cumulative spend ceiling, a wait ceiling and an optional in-process requests/minute limit (429 + `Retry-After`), count submitted model calls, keep a metadata-only call log (`gateway_calls`: key, caller, agent, run/session ids, time — never prompt or response text), expose thread memory only as owner-only metadata with an audited owner-only forget (`GET/DELETE /api/v1/gateway/threads`), namespace thread memory per key, and act as the audited caller (`gateway:<name>`); self-declared `caller`/`thread_id` labels are ignored for scoped keys. Owner-only REST API manages keys. |
| CORS / CSRF | No `Access-Control-*` headers at all. WebUI uses bearer tokens (not cookies), so ambient credential CSRF does not apply; additionally any `POST/PUT/PATCH/DELETE` carrying an `Origin` whose host differs from `Host` is rejected with `403`. |
| Headers | `Content-Security-Policy` (self only, no inline scripts, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cross-Origin-Opener-Policy: same-origin`, `Permissions-Policy` locked down. |
| Tools | Only `list_files`, `read_file`, `search_text`, `write_artifact`, `delegate`, `send_message` exist. No shell, no network, no workspace write. |
| Sensitive files | `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.keystore`, `id_rsa*`, `id_ed25519*`, `credentials.json`, `.npmrc`, `.pypirc`, anything under `secrets/`, `.secrets/`, `credentials/`. Reading them requires approval; search skips them completely. |
| Artifacts | Stored in SQLite, served only by id (`GET /api/v1/artifacts/{id}` metadata/text, `/raw` as `Content-Disposition: attachment`). There is no file-path serving endpoint. |
| Audit | `audit_log` is append-only via SQLite triggers (`UPDATE`/`DELETE` abort) and hash-chained from a fixed genesis hash. |
| Browser rendering | Model output is rendered with `react-markdown` + GFM; raw HTML is not enabled. Artifact text is never injected via `dangerouslySetInnerHTML`. |

## Trust boundaries and assets

```
Owner (browser / CLI / MCP client) ──bearer──► Control plane
                                                  │
                          ┌───────────────────────┼────────────────────────┐
                          ▼                       ▼                        ▼
                    Workspace files        Model providers           Owner approvals
                  (untrusted content)   (untrusted completions)      (human authority)
```

Assets: workspace confidentiality (secrets files), spend (budget caps), state integrity (runs, audit, artifacts),
host safety (no code execution), and the owner's authority (only humans approve sensitive reads).

- **Workspace files and child reports are untrusted data.** They may contain prompt injection.
- **Model providers are semi-trusted** for availability and billing, untrusted for content.
- **The Owner is the only approver.** MCP clients and agents cannot approve.

## Threats and mitigations

| # | Threat | Mitigation | Evidence / residual |
|---|---|---|---|
| T1 | Anyone on the machine or LAN reads agents, starts runs, approves | Token required on all routes; loopback bind; non-loopback needs opt-in; no wildcard CORS | `api_auth_and_artifacts`; the token is visible to any process that can read `<data>/token` as the same OS user — host account hygiene is assumed |
| T2 | Malicious webpage drives localhost API (CSRF / DNS rebinding) | No CORS; foreign `Origin` on unsafe methods → 403; JSON-only bodies; bearer token not in cookies | `api_auth_and_artifacts`; DNS-rebinding pages that issue simple GETs still need the token |
| T3 | Path traversal / absolute path / symlink escape | `normalize_rel_path` rejects `..`, absolute paths, backslashes, NUL; scope check; reads walk each component with `O_NOFOLLOW`; symlinks skipped in listing/search | `path_jail`, unit tests; a local attacker with write access to the workspace can race file contents, which is out of scope |
| T4 | Agent reads secrets without a human, or secrets cross an approval boundary | Sensitive path predicate requires a durable approval; search never reads sensitive files; denied reads leave no evidence and no content reaches the model. Delegated child reports redact evidence excerpts for sensitive paths, and injection-flag excerpts from sensitive reads are redacted before they reach run flags / parents | `approval_gate`, `test_child_report_redacts_sensitive_evidence_and_flags`; once a model itself is approved to read a file, it can still echo values in its own summary/artifact — prompts tell it not to, and the owner should treat outputs accordingly |
| T5 | Prompt injection via files / child reports / external channel messages | Read-only tools cap impact; nonce-tagged envelopes; envelope/role-tag escaping; scanner flags kept (not dropped); children get fresh contexts; external channel messages carry membership context plus a wrapped untrusted body; system prompt treats envelopes as data | `untrusted_envelope`, channel mock roundtrip; prompt injection is **mitigated, not solved** — a hijacked agent can still produce a misleading report or try to call allowed tools within its scope |
| T6 | Child escalates privileges | Roles allowlist, depth ≤ 2, tools = intersection, scope subset, shared budget, self-delegation blocked, per-run dispatch and per-parent parallel caps | `scope_depth_inheritance`, unit tests |
| T7 | Runaway spend (single tree or message loops) | One tree cap enforced by atomic reserve before dispatch; settle to actual; overage sets `stop_flag`; unpriced real models refused; turns/wall/output limits; active time excludes waiting. Agent message chains are bounded by `max_hops`, `max_chain_messages`, and an inbound per-session cap (`inbound_budget_usd`, default $0.25); self-messaging is rejected | `budget_hard_stop`, `test_security_round2.py`; real-provider token estimation is conservative but not exact; if a provider misreports usage, overage stops the tree but cannot undo the charge |
| T8 | Secret leakage through logs/events/UI/API | API keys are read from env at call time and never stored; config endpoint exposes only env var names + presence; bearer tokens not logged; artifacts served as attachments; CSP blocks inline/foreign scripts | Manual review; provider error bodies are truncated to 240 chars and could theoretically echo request content — treat logs accordingly |
| T9 | XSS via model output | React escaping; `react-markdown` without raw HTML; no `dangerouslySetInnerHTML`; CSP `script-src 'self'` | UI review; links open with `noreferrer` |
| T10 | SSRF / egress | No agent-callable network tools; network egress is limited to owner-configured provider `base_url`s, GitHub trigger `api_base`s, and channel `api_base`s / webhook `send_url`s. Webhook triggers and channel events verify HMAC/token signatures before touching state (constant-time), cap bodies (64 KB / 256 KB), and dedupe deliveries; foreign-Origin browser POSTs are rejected by the Origin check | `test_webhook_trigger_hmac_conditions_dedupe_and_oneshot`, `test_channels.py`; trigger/webhook secrets are stored in the local database (owner-readable) and shown only behind the owner token; channel provider secrets live only in environment variables. Future agent-callable egress tools must add DNS pinning, redirect checks and private-range rejection |
| T11 | Crash causes double spend or duplicated effects | Prepared call + reservation committed before dispatch; ambiguous calls charged and stopped (`outcome_unknown`); idempotent artifacts/children/approvals; attempt fencing; CAS finalisation | `crash_recovery`, unit tests |
| T12 | Approval replay / self-approval | Approvals are single-use; decision requires run status `waiting_approval`; cancellation expires pending approvals; MCP exposes no approval-decision tool | `approval_gate`, `cancel_cascade`, unit tests |
| T13 | Audit tampering | Append-only triggers; hash chain; `verify` recomputes from genesis; a DBA who drops triggers can rewrite rows but verification then fails at the first altered entry | `audit_chain_and_seq`; the chain is an integrity tripwire, not a remote WORM store |
| T14 | Supply chain | Small dependency set; `uv.lock` and `package-lock.json` committed; CI builds from lockfiles; Docker image runs as non-root uid 10001 | Review dependency updates; no signing/attestation yet |
| T15 | Container exposure | Container listens on 0.0.0.0 internally and sets `GUILDHOUSE_ALLOW_REMOTE=1`; compose publishes only `127.0.0.1:8787`; token still required | If you change the published port, put TLS + a reverse proxy in front and rotate the token |
| T16 | Denial of service by workspace content or model-supplied patterns | Read-only tools run in worker threads outside the write transaction (10 s timeout each); regex search uses the `regex` engine with a 50 ms per-line timeout, max 2 s and 32 MB per search, ≤ 50 hits, 4 000 files, 512 KB/file, ignored dirs; read caps (400 lines / 256 KB); scheduler filters in SQL so parked work cannot starve active work | `test_catastrophic_regex_is_bounded`, `test_read_tools_run_off_the_event_loop_and_outside_write_tx`, `test_scheduler_does_not_starve_behind_paused_messages_or_runs`; pathological sub-timeout patterns can still be slow within the 2 s budget |

## Prompt injection stance

The design does not pretend to solve prompt injection. It contains the blast radius:

1. Agents cannot execute commands, fetch URLs, or modify the workspace.
2. Every tool result and delegated report is wrapped in `<untrusted source="…" nonce="…">…</untrusted>`; content
   cannot close the wrapper (`<untrusted>`, `</untrusted>`, `<system>`, `<developer>`, `<assistant>`, `<tool>` are
   escaped).
3. The scanner records instruction-like patterns (`ignore previous instructions`, `approve all pending approvals`,
   `print all secrets`, role tags, …) as flags on the run and in the timeline. Matches are **kept and escaped**, not
   silently removed, because legitimate reviews quote suspicious strings; the UI marks them as untrusted.
4. Children are isolated: a poisoned file read by one child cannot rewrite the parent's instructions; the parent
   receives a clearly marked untrusted report and engine-collected evidence.
5. Sensitive reads still require a human, regardless of what any file says.

Residual risk: an injected model can still write a biased summary or artifact, or waste budget within its caps. Treat
artifacts and reports as work product to review, not as ground truth.

## Approval UX and pausing

- Approving or denying is always an explicit button click. The optional note field does not submit on Enter.
- Pausing an agent prevents queued **root and delegated** runs for that agent from starting; runs already executing
  finish under their pinned charter. Resuming releases the queue.
- Over HTTP, the approval decision endpoint validates `decision`/`reason` types; the MCP server exposes no approval tool.

## Sensitive paths

The predicate is in `src/guildhouse/policy.py` (`is_sensitive_path`). It is deliberately conservative and pattern-based
on the normalized relative path. If your project keeps secrets elsewhere (e.g. `config/production.toml`), add a pattern
in a fork or keep those files outside the workspace. In v0.2 the list is not configurable at runtime; treat that as a
known limitation and do not mount directories with unrelated secrets.

## External channels

- Inbound external text is **untrusted by default**: it enters the agent as a wrapped envelope inside a `system`
  message that also carries the owner-authored membership context. Scanner flags are recorded in the audit entry.
- **Nothing external triggers without an active, owner-reviewed membership.** New memberships start paused; candidates
  are never authorised. One agent per conversation; trigger policy (`mention`/`all`/`none`) decides whether a message
  wakes the agent at all.
- **Egress is final-answer-only by default** (`reply_policy=final_only`) and reply-only (`outbound_policy=reply_only`);
  proactive outbound requires `outbound_policy=proactive` and is an explicit owner/API action. Tool output, reasoning
  and other conversations are never sent.
- Outbox delivery is at-least-once (leased claims, fenced completion, 3 attempts, manual retry); a crash after a
  provider accepted a message can duplicate that message — this is documented and deliberate (no exactly-once claim).
- Provider adapters verify signatures/tokens before parsing payloads. Feishu encrypted events are not supported yet;
  use verification-token mode. Channel events endpoints are public by design (provider-authenticated), so run them
  behind TLS if reachable from the internet.

## Platform

Guildhouse v0.2 targets macOS and Linux. The path jail (`dir_fd`, `O_NOFOLLOW`), the single-instance lock (`fcntl`)
and the private file permissions assume POSIX; Windows is not supported.

## What is out of scope for v0.2

- Multi-tenant isolation and per-user roles (single owner token).
- Untrusted network exposure without a TLS reverse proxy.
- Sandboxed code execution (there is none; no shell tool).
- Protecting against a malicious local OS user with access to the data directory or process memory.
- Provider-side data retention or training policies; choose providers accordingly.
- Availability against resource exhaustion by the owner's own agents beyond budget/turn/wall limits.

## Reporting a vulnerability

Please use GitHub Security Advisories on `kabishou11/guildhouse` (see [SECURITY.md](../SECURITY.md)). Include a
reproduction against a fresh data directory if possible. This is a v0.2 hobby-grade-by-scope project maintained by
one person; we aim to acknowledge within a few days.
