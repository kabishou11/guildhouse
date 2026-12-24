# Contributing to Guildhouse

Thanks for wanting to make the office better. This is a v0.2 project: small surface, strong invariants, boring
reliability. Please open an issue to discuss anything larger than a bug fix before writing lots of code.

## Setup

Requirements: [uv](https://docs.astral.sh/uv/), Node 24+, npm, Python 3.13 (uv reads `.python-version`). Docker and
Google Chrome/Chromium are only needed for container and UI checks.

```sh
make install      # uv sync --extra dev --extra mcp + npm ci (web/)
make web          # build the WebUI into src/guildhouse/static
uv run guild prove
uv run pytest -q
```

## Everyday commands

| Command | Purpose |
|---|---|
| `make lint` / `uv run ruff check src tests` | Style + import + bugbear checks |
| `uv run pytest -q` | 119 tests: units, runtime extras, providers, review regressions, live server + SSE, CLI, MCP, automations, channels, teams & topics |
| `uv run guild prove [--json] [--only name]` | 18 deterministic end-to-end invariants |
| `make build` | WebUI + `uv build` (wheel/sdist include the built UI) |
| `make docker` | Multi-stage Docker image |
| `uv run guild demo` | Offline guided demo on `127.0.0.1:8787` |

## Where to change what

| If you want to… | Look at |
|---|---|
| Add/change a tool or argument schema | `src/guildhouse/tools.py`, `jail.py`, `policy.py`, `tests/` |
| Change run/approval/budget/crash behaviour | `src/guildhouse/runtime.py`, `budget.py`, `ledger.py` — add a `guild prove` scenario or fault-injection test with every behaviour change |
| Add an endpoint or CLI command | `api.py` + `cli.py`, plus a test in `tests/test_api_live.py` or `tests/test_cli_local.py` |
| Change the schema | `schema.sql` + `service.py`/`runtime.py` queries; bump `SCHEMA_VERSION` and add a migration path before changing existing databases |
| Touch the WebUI | `web/src/` (`components/ui.tsx` for primitives, `pages/` for routes). Run `npm run build` and verify in a real browser |
| Adjust providers/pricing | `providers/`, `config.py`, `docs/providers.md` |

## Invariants we will not trade away

1. Only committed state transitions make work runnable. No long transactions across model/tool calls.
2. An in-flight model call at crash time is never silently re-dispatched; reservations are accounted conservatively.
3. Every effect (artifact, child, approval, message) is idempotent on a durable `(run, tool_call)` key.
4. Approvals are single-use, human-only, and cannot revive a cancelled run.
5. Child context contains only the brief; tools/scope only narrow; budgets share the tree cap.
6. Engine-collected evidence, never model self-report.
7. No shell, network or workspace-write tools in the core allowlist.
8. Defaults stay local-first and token-gated.

If a change seems to require breaking one of these, open an issue first.

## Tests and proofs

- Prefer adding a deterministic scenario over a long prose claim. `prove.py` is the showcase; update
  `docs/evidence/prove.txt` with `COLUMNS=240 NO_COLOR=1 uv run guild prove > docs/evidence/prove.txt` when outputs or
  scenario details change.
- Fault injection uses `Runtime.failpoints` (`after_llm_prepare`, `after_provider_response`, `after_llm_settle`,
  `after_tool_batch`).
- UI changes: rebuild (`cd web && npm run build`), relaunch or reuse `guild demo`, and click through the affected flow
  in a browser (login, run detail approval, artifact modal, agents, ledger, search). Include a screenshot in the PR
  if visuals changed.

## Pull requests

- Keep PRs focused; one behaviour per PR is ideal.
- Update docs when user-visible behaviour, configuration or APIs change (`README*.md`, `docs/`, `CHANGELOG.md`).
- Make sure `uv run ruff check src tests`, `uv run pytest -q`, `uv run guild prove` and `cd web && npm run build` pass.
- Never commit real API keys, tokens or private research data. Use `mock/*` scripts in tests.
- By contributing you agree your work is licensed under MITNC-1.0 (MIT + NO CLAUDE; see [LICENSE](LICENSE)).

## Code style

- Python 3.11+ syntax, type hints where they clarify, line length 120, ruff rules E/F/I/UP/B.
- Comments explain *why* (a non-obvious invariant, a crash window, a security reason), not *what*.
- React + TypeScript strict mode; Tailwind v4 utility classes + the primitives in `components/ui.tsx`. Do not add raw
  HTML rendering for model output.
- New dependencies: justify them in the PR; core should stay small.

## Security

Do not open public issues for vulnerabilities — see [SECURITY.md](SECURITY.md).
