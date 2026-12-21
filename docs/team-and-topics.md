# Teams, groups and Topics

Two additions bring Guildhouse's organisation model to parity with CodexLoom's: explicit **reporting lines and
collaboration groups**, and **Topics** as durable cross-agent coordination records.

## Reporting lines

- `POST /api/v1/team/relations {parent, child}` (or `guild team relate PARENT CHILD`, or the Team page) makes `child`
  report to `parent`.
- Rules: an agent reports to **at most one** manager; self-relations are rejected; cycles are rejected; adding the same
  line twice is idempotent.
- Reporting lines are **records, not authority**. They never grant delegation or messaging rights; those come from a
  charter and are enforced by the runtime. Removing a manager or changing the structure never invalidates charters.
- Stored in `org_relations`, audited as `org.relation.created` / `org.relation.removed`.

## Collaboration groups

- `POST /api/v1/team/groups {name, purpose}` then `POST /api/v1/team/groups/{id}/members {agent, responsibility}` (or
  `guild team group-new …`, `guild team group-add …`).
- A group is a named cross-functional crew (e.g. `release-crew`) with a purpose and members carrying a free-text
  responsibility. Group membership is descriptive; it does not change charters.
- Members can be upserted (re-adding updates the responsibility), removed, and groups deleted; all audited as
  `group.*`.

`GET /api/v1/team` returns `{org, relations, groups}`: the delegation graph from charters, the reporting lines and the
groups. The **Team** page renders the org chart (manager → reports), the delegation map, and group cards with inline
editing.

## Topics

A **Topic** is a thin, durable coordination record for work that spans multiple runs, days or agents. It executes
nothing — runs do — and it is not a chat room, a task tree or a second source of truth for external facts.

| Field | Meaning |
|---|---|
| `title`, `purpose`, `completion_boundary` | What this topic is, why it exists, and what counts as done |
| `responsible_agent_id` | Exactly one accountable agent |
| `participants[]` | Agents with a topic-scoped responsibility (`agent`, `responsibility`) |
| `brief {summary, facts, next, limitations, version, updated_by}` | Versioned current truth: the cross-domain conclusion, verified facts, the next concrete action, open limitations |
| `waiting_on` | The external condition currently blocking progress; non-empty switches status to `waiting` |
| `result_ready_version` | Set when the responsible agent publishes a result; equals the brief version at publication |
| `links[]` | Evidence references (`run`, `artifact`, `url`, `pr`, `doc`, `message`, `other`) |
| `activity[]` | Causal log with strictly contiguous `seq`, actor, type and payload |

### Status

```
active ⇄ waiting ──result_ready──► resolved ──archive──► archived
   ▲                                   │                     │
   └────────────── reopen ─────────────┴─────────────────────┘
```

- `waiting` is entered by setting `waiting_on`; clearing it returns to `active`.
- `resolved` is only set by **result ready** (the responsible agent or the owner). It records
  `result_ready_version = brief_version` and `closed_at`.
- `reopen` (from `resolved` or `archived`) returns to `active` and clears `result_ready_version` / `closed_at`; the
  brief version keeps increasing.
- Archived topics reject brief/waiting/result changes until reopened. Resolving/archiving a topic does **not** cancel
  or interrupt any run, schedule or trigger.

### Versioning and permissions

- Brief updates use **optimistic locking**: pass `if_version` (the version you read). A mismatch returns `409` with the
  current version; re-read and retry. Every actual change increments `brief_version` and records who changed it.
- Owners can do everything through the API/UI/CLI. Agents act through the `topic_update` tool and only for topics they
  belong to:

| Actor | `note` | `brief` | `waiting_on` | `result_ready` |
|---|---|---|---|---|
| Responsible agent | yes | yes (with `if_version`) | yes | yes (optional `note` becomes the result note) |
| Participant | yes | no (`policy_denied`) | no | no |
| Non-member | no (`policy_denied`) | no | no | no |
| Owner (API/UI/CLI) | — | yes | yes | yes |

Enabling the tool in a charter adds `topic_update` to the run's tools. The system prompt explains the rules. A
`topic_conflict` tool error (stale `if_version`) is returned to the model as a normal error result so it can re-read
and retry.

### Search

Topic titles, purpose, completion boundary, the four brief fields and `waiting_on` are indexed in `search_fts` under
kind `topic` (re-indexed on every change, removed/replaced on update). `guild search "…" --kind topic` or the Search
page find topics alongside messages, reports and artifacts. Notes in the activity log are not indexed.

### API surface

| Method & path | Purpose |
|---|---|
| `GET /api/v1/topics?status=&limit=` | List topic summaries |
| `POST /api/v1/topics` | Create with `title`, `purpose`, `completion_boundary`, `responsible`, optional `participants[]`, `brief{}`, `waiting_on` |
| `GET /api/v1/topics/{id}` | Full detail: brief, participants, links, activity |
| `PATCH /api/v1/topics/{id}` | Owner edit of title / purpose / completion boundary / responsible |
| `POST /api/v1/topics/{id}/brief` | Update brief fields with optional `if_version` |
| `POST /api/v1/topics/{id}/waiting` | Set/clear `waiting_on` |
| `POST /api/v1/topics/{id}/result` | Publish result ready (optional `note`) |
| `POST /api/v1/topics/{id}/archive`, `/reopen` | Archive / reopen |
| `POST /api/v1/topics/{id}/participants`, `DELETE …/participants/{agent}` | Manage participants |
| `POST /api/v1/topics/{id}/links`, `DELETE …/links/{link_id}` | Manage evidence links |

CLI examples:

```sh
guild --data ~/.guildhouse topic new "Release 0.2 readiness" \
  --responsible chief --purpose "Coordinate readiness checks" \
  --completion "Lead publishes a verified readiness brief" \
  --summary "Kickoff: candidate not verified" \
  --participant "scout::runs the checklist" --participant "auditor::audits evidence"
guild --data ~/.guildhouse topic brief tpc_… --summary "Checklist complete" --next "Auditor sign-off" --if-version 1
guild --data ~/.guildhouse topic waiting tpc_… "auditor sign-off"
guild --data ~/.guildhouse topic result tpc_… --note "Sign-off attached"
guild --data ~/.guildhouse topic link tpc_… --kind url --ref https://example.test/release/0.2 --label "Checklist"
guild --data ~/.guildhouse topic show tpc_…
```

### What Topics deliberately are not

- Not a run, goal, chat or group chat: there is no topic-level busy state, budget or reservation.
- Not shared memory: agents do not read each other's contexts; the brief is the only shared narrative and evidence
  stays in runs/artifacts/links.
- Not automatic: creating or resolving a topic never sends messages or starts runs on its own. Pair it with
  `send_message`, approvals or schedules if work should be triggered.

## Message chains and inbound budgets

Beyond topics, agent-to-agent messaging is bounded so a prompt-injected agent cannot loop messages forever:

- Self-messaging is rejected in charter validation.
- Each agent-sent message records `source_run_id`, `chain_id` and `chain_hop`; sessions inherit them from the message
  that started them.
- `messaging.max_hops` (default 2, max 5) caps the forwarding depth of a chain; `messaging.max_chain_messages`
  (default 4, max 20) caps how many agent-sent messages a chain may contain. Exceeding either returns a
  `policy_denied` tool error asking the agent to finish and summarise.
- Sessions started by an agent message are capped at `min(charter cap, messaging.inbound_budget_usd)` (default
  `$0.25`), so the total spend of a chain is bounded even if agents ping-pong.

Migration: schema **v2** creates the organisation and topic tables and adds `messages.topic_id` (reserved for causal
message linking); schema **v3** adds the message-chain columns (`messages.source_run_id/chain_id/chain_hop`,
`sessions.chain_id/chain_hop`). Existing databases are upgraded automatically on first open (`migrations/v2.sql`,
`migrations/v3.sql`); newer schemas are refused.
