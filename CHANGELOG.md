# Changelog

All notable changes to Guildhouse are documented here. The format follows Keep a Changelog and SemVer.

## [0.1.0] — 2026-12-21

First public release: a local-first, self-hosted governed runtime for long-lived AI agent teams.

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
- No Schedules, Triggers, Topics, external channels, write tools or network tools yet (roadmap).
- No event retention/compaction; no PyPI publication (install from the release wheel or source).
