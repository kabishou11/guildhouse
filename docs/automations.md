# Schedules & triggers

Automations wake long-lived agents without a human typing a prompt. Both mechanisms reduce to the same durable primitive:
**an idempotent occurrence message** in the `messages` ledger. Once inserted, the normal dispatcher creates a root run
under the agent's charter — budgets, approvals, read-only tools and receipts apply unchanged.

```
schedule / webhook / GitHub poll ──► message (origin, origin_ref, occurrence_key UNIQUE) ──► root run ──► receipts
```

## Schedules

A schedule fires a prompt on a cron cadence into an agent's queue.

```sh
guild --data ~/.guildhouse schedule new "Morning queue triage" \
  --agent scout --cron "0 9 * * 1-5" --timezone Asia/Shanghai \
  --prompt "Triage the open queue and summarize the top three risks with evidence." \
  --budget 0.20
guild --data ~/.guildhouse schedule ls
guild --data ~/.guildhouse schedule run sch_…      # fire now (manual occurrence)
guild --data ~/.guildhouse schedule pause sch_…    # resume recomputes next_run_at from now
guild --data ~/.guildhouse schedule rm sch_…
```

- **Cron**: standard 5-field (`minute hour day-of-month month day-of-week`), validated with `croniter`; seconds-style
  6-field expressions accepted by croniter also work. `timezone` is an IANA name (`UTC`, `Asia/Shanghai`, …) and the
  next run is stored in UTC (`next_run_at`).
- **Idempotent occurrence**: when due, the reconciler computes `occurrence_key = schedule:<id>:<scheduled_at>` inside one
  transaction: it inserts the message (unique index on `occurrence_key`; duplicates return the existing message) and
  advances `next_run_at`. A crash before commit re-fires the same occurrence once; a replay after commit creates nothing.
- **No stampedes**: the next run is always computed strictly after `max(now, scheduled_at)`, so after downtime a
  schedule produces at most one catch-up occurrence, not a burst.
- **Budget**: optional `budget_usd` (≤ the agent's charter cap) is stored on the occurrence message and caps the
  resulting session tree. Without it, the agent's normal charter cap applies.
- **Paused agents**: the scheduled message simply stays `queued`; dispatch resumes when the agent is unpaused.
- **Prompt validation**: 8–8000 characters; name 2–80.
- **Manual run**: `POST /api/v1/schedules/{id}/run` (or `schedule run`) inserts a manual occurrence with a fresh key and
  does not move `next_run_at`.
- Re-running a schedule early does not skip the next scheduled run.

## Webhook triggers

```sh
guild --data ~/.guildhouse trigger new "Deploy failure page" \
  --agent scout \
  --kind webhook \
  --config '[{"path":"action","equals":"deploy_failed"},{"path":"env","in":["prod","staging"]}]' \
  --prompt-template "Deployment failed in {env} for {service}. Investigate and summarize."
```

The command prints the trigger id, hook path (`POST /api/v1/hooks/<trigger_id>` on your Guildhouse server) and a random
signing secret.

### Calling the hook

```sh
BODY='{"action":"deploy_failed","env":"prod","service":"billing"}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | awk '{print $NF}')"
curl -sS -X POST "http://127.0.0.1:8787/api/v1/hooks/$TRIGGER_ID" \
  -H 'Content-Type: application/json' \
  -H "X-Guildhouse-Signature: $SIG" \
  -H "X-Guildhouse-Delivery: $DELIVERY_ID" \
  -d "$BODY"
```

- **Authentication**: `X-Guildhouse-Signature: sha256=<hex hmac_sha256(secret, raw_body)>`, compared in constant time.
  Missing/invalid → `401`. The owner bearer token is **not** used for hooks. (The server's Origin check still rejects
  browser cross-origin POSTs; server-to-server callers do not send `Origin`.)
- **Conditions**: optional list (≤ 10) of `{path, equals | in | exists}` evaluated on the JSON body. All must match.
  Dotted paths (`actor.login`, `pull_request.base.ref`) are supported. A signed but unmatched event returns
  `202 {"matched": false, "fired": false}` and creates nothing.
- **Dedupe**: `X-Guildhouse-Delivery` (or the SHA-256 of the body when absent) becomes part of
  `occurrence_key = trigger:<id>:<delivery>`. Re-delivering the same id returns
  `202 {"fired": false, "duplicate": true, "message_id": …}` — even for a one-shot trigger that disabled itself after
  the first fire.
- **One-shot**: after the first successful fire the trigger disables itself (`enabled=false`); new events get `409`
  until the owner re-enables it.
- **Limits**: body ≤ 64 KB (`413` otherwise), JSON object required (`400`), prompt template ≤ 8000 chars, rendered
  prompt truncated to 8000 chars. Unknown placeholders stay literal.
- **Prompt rendering**: `{field}` placeholders are replaced from the flattened JSON (`{env}`, `{actor.login}`, …);
  `{payload}` renders the whole JSON. The webhook prompt is the message body of a `system`-origin message
  (`origin='trigger'`), so normal agent charters apply.

## GitHub triggers

Two polling trigger kinds reuse the same pipeline:

```sh
# New or updated PRs labelled review-me targeting main
guild --data ~/.guildhouse trigger new "PR review" --agent reviewer \
  --kind github_pull_request \
  --config '{"repo":"acme/demo","interval_s":60,"base_branch":"main","label":"review-me"}' \
  --prompt-template "Review PR #{number}: {title} by {author} ({head} -> {base}) {url}"

# Failed or timed-out CI runs on main
guild --data ~/.guildhouse trigger new "CI failures" --agent oncall \
  --kind github_workflow_run \
  --config '{"repo":"acme/demo","interval_s":60,"workflow":"ci.yml","branch":"main","conclusions":["failure","timed_out"]}' \
  --prompt-template "Workflow {workflow} on {branch} finished with {conclusion}. See {url}"
```

- **Config keys**: `repo` (`owner/name`, required), `interval_s` (1–3600, default 30), `api_base` (default
  `https://api.github.com`; owner-configured only), `token_env` (env var name, default `GITHUB_TOKEN`; unauthenticated
  polling works for public repos at lower rate limits).
  - `github_pull_request`: optional `base_branch`, `label` (required label), `draft` (boolean filter).
  - `github_workflow_run`: optional `workflow` (name, path or file name), `branch`, `conclusions` (subset, default
    `["failure"]`).
  - Both: `fire_on_first_poll` (default `false`).
- **Baseline first**: the first successful poll records current items in `state.seen` **without firing**. Creating a
  trigger therefore never dispatches runs for pre-existing PRs or runs. Set `fire_on_first_poll: true` to opt out.
- **What fires**: a PR fires when its `updated_at` changes; a workflow run fires when a new `run_attempt` (or updated
  run) matches the filters and conclusions. Occurrence keys are `trigger:<id>:pull:<number>:<updated_at>` and
  `trigger:<id>:run:<run_id>:<run_attempt>`. Unchanged items never re-fire. `state.seen` is bounded to 300 entries.
- **Polling**: a background poller in the runtime checks due triggers every few seconds; HTTP failures back off
  (`max(10, min(interval_s, 60))` seconds) and record `state.last_error` without touching the baseline. Polling uses
  `GITHUB_TOKEN` when present; tokens are read from the environment at request time and never stored.
- **Setup UI** shows seeded item count, last poll time and the last poll error for each trigger.

Outbound egress here is only to the configured `api_base` (GitHub by default) or your own webhook senders — there are
still no agent-callable network tools.

## API surface

| Method & path | Purpose |
|---|---|
| `GET/POST /api/v1/schedules` | List / create schedules |
| `GET/PATCH/DELETE /api/v1/schedules/{id}` | Inspect, update (`name`, `cron`, `timezone`, `prompt`, `budget_usd`, `enabled`), delete |
| `POST /api/v1/schedules/{id}/run` | Fire a manual occurrence |
| `GET/POST /api/v1/triggers` | List / create triggers (secret returned) |
| `GET/PATCH/DELETE /api/v1/triggers/{id}` | Inspect, update (`enabled`, `one_shot`, `config`, `prompt_template`, `name`), delete |
| `POST /api/v1/hooks/{trigger_id}` | **Public** webhook ingress (HMAC-authenticated) |

The **Automations** page in the WebUI exposes both flows: create/pause/run/delete schedules; create triggers with
kind-specific forms, copy hook URL/secret, see fire counts and poll state, enable/disable/delete.

## Auditing

Every create/update/delete/fire emits an audit entry (`schedule.*`, `trigger.*`). Occurrence messages, their runs,
approvals, usage and audit receipts are linked through `origin`, `origin_ref` and `occurrence_key` in the `messages`
table (schema v4). `guild audit verify` covers them like any other action.

## Limits and non-goals

- Schedules target one agent with one prompt; fan-out is still done by the agent via `delegate`.
- Pollers are single-process (like the rest of v0.2): a data directory is owned by one runtime. Multiple runtimes would
  need leader election; the occurrence keys make the message side idempotent regardless.
- GitHub polling is list-based (30 newest open PRs / 30 newest runs per poll) with a `seen` map, not a full webhook
  receiver or event log; extremely busy repositories should filter with labels/branches/conclusions or use a webhook
  forwarder.
- No external outbound notification channels yet; channel delivery is a separate feature.
