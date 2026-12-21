# Security Policy

Guildhouse is a local-first control plane that can read files, spend money on model calls and run autonomous
multi-agent tasks. We take reports about its boundaries seriously.

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | yes (current) |

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Use GitHub's private vulnerability reporting:
`https://github.com/kabishou11/guildhouse/security/advisories/new` (Security → Report a vulnerability).

Helpful reports include:

- affected version / commit and your OS;
- a minimal reproduction against a fresh data directory (ideally using the offline `mock` provider, no real keys);
- what boundary you crossed or what invariant broke (e.g. token bypass, path jail escape, approval replay, budget
  overspend, crash-induced duplicate effect, XSS).

We aim to acknowledge within a few days and will credit reporters in the advisory unless you prefer otherwise. This is
a small v0.2 project, so please calibrate disclosure timelines accordingly.

## Scope

**In scope (v0.2):**

- Authentication / Origin / CORS bypass on the HTTP API or SSE stream.
- Path jail escapes via `read_file`, `list_files`, `search_text` (traversal, absolute paths, symlinks, scope widening).
- Reading sensitive files without an approval, replaying/reviving an approval, or bypassing the approval via search/MCP.
- Escaping delegation limits (roles, depth, tool intersection, scope subset, budgets, dispatch/parallel caps).
- Budget hard-cap bypass at admission (spending without fit) or silent re-dispatch of an `outcome_unknown` call.
- Duplicate effects after restart/crash (artifacts, children, approvals, messages).
- XSS / HTML injection through model output, artifact content, search snippets or audit data.
- Token or API-key leakage through API responses, events, UI, logs or artifacts.
- Audit-chain forgery that `guild audit verify` fails to detect.
- Docker image running as root or exposing more than documented.

**Out of scope / known limitations (documented in [docs/security.md](docs/security.md)):**

- A malicious local OS user with read access to the data directory/token/process memory.
- Prompt injection causing misleading reports or artifacts within the agent's allowed read-only scope (it is mitigated,
  not eliminated).
- Secrets deliberately placed in the workspace and then approved for reading by the owner.
- DoS by the owner's own agents beyond the built-in turn/time/budget limits (e.g. pathological regex CPU use inside one
  search).
- Exposing the service to the internet without TLS/reverse proxy.
- Provider-side data handling.

## Automated checks

`uv run guild prove` runs 18 invariant scenarios including `path_jail`, `approval_gate`,
`scope_depth_inheritance`, `budget_hard_stop`, `crash_recovery`, `cancel_cascade`, `audit_chain_and_seq`,
`api_auth_and_artifacts`, `message_chain_limits`, `webhook_trigger_security` and `channel_roundtrip`. CI runs it together with the pytest suite (unit, adapter, fault-injection, live HTTP/SSE) and
builds the Docker image.
