# Channels — governed external conversations

Channels let people outside Guildhouse talk to long-lived agents (Slack, Feishu/Lark, or a signed webhook bridge) without
turning the office into an open inbox. The model is **Connection → Conversation Candidate → Membership → Inbox →
Handling (normal root run) → Outbox**.

```
provider event ──► verify signature/token ──► Inbox (dedupe) ──► Membership? active? trigger matches?
                                                    │ no                    │ yes
                                                    ▼                       ▼
                                            ignored + candidate     durable message (untrusted envelope)
                                                                             │
                                                                       normal root run
                                                                             │ final answer
                                                                             ▼
                                                                     Outbox (policy) ──► provider send (lease, retries)
```

## Objects

| Object | Meaning |
|---|---|
| **Channel** (Connection) | A provider integration instance: `mock`, `slack`, `feishu` or `webhook`. Config stores only **env var names** for secrets and optional API bases. |
| **Address** | Maps an agent to its external identity on a channel (Slack bot user id, Feishu `open_id`, …) for structured-mention matching. |
| **Candidate** | A conversation observed inbound with no membership yet. It never triggers an agent or grants reply rights; the UI offers “Configure membership”. |
| **Membership** | The authorisation and behaviour contract for one conversation × one agent: `purpose`, `role`, `guidance`, `trigger_policy` (`mention` / `all` / `none`), `reply_policy` (`final_only` / `none`), `outbound_policy` (`reply_only` / `proactive` / `none`), `trust_domain`, `status` (`paused` / `active`), `version`. **New memberships always start paused.** |
| **Inbox** | Every verified inbound event, deduped by `(channel, external_message_id)`. Status: `received → queued → replied / done`, or `ignored / failed`. |
| **Outbox** | Final answers queued for delivery under the membership policy (plus explicit proactive sends). Status: `queued → sending → sent` or `failed` after 3 attempts. |

## Security and policy boundaries

- **Verification happens in the adapter before anything else** (see per-provider details). Unverified requests get `401`
  and never create inbox rows.
- **Only active memberships can trigger runs.** Paused memberships, missing memberships and non-matching trigger
  policies are recorded as `ignored` (with a reason) and audited.
- **Trigger rules**: `all` triggers on every message; `mention` triggers on DMs and on group messages whose structured
  mentions contain one of the agent's addresses on that channel (or the agent name, useful for mock/webhook bridges);
  `none` records only. Hand-typed `@name` is not a mention in Slack/Feishu adapters — only structured mentions count.
- **Context injection**: the agent's message contains the channel name, conversation, membership purpose/role/guidance,
  policies, sender and the **untrusted external body wrapped in a nonce envelope** (scanner flags recorded in the
  audit entry). It is a normal `system`-origin message, so the agent's charter, tools, budgets, approvals and receipts
  apply unchanged.
- **Reply rules**: only the final answer is ever considered for delivery — never thoughts or tool output.
  `reply_policy=none` or `outbound_policy=none` marks the inbox row `done` with no outbox row. `reply_only` (the
  default) allows replies to inbound messages only; **proactive** outbound requires `outbound_policy=proactive` and is
  explicit via `POST /api/v1/memberships/{id}/send`.
- **Failure handling**: if the run fails/cancels or produces no text, no external message is sent (inbox `failed` /
  `done`). Outbox delivery is **at-least-once**: claims take a 60 s lease with an owner token; completion is fenced on
  that token; failures retry with exponential backoff base `GUILDHOUSE_OUTBOX_RETRY_S` (default 5 s → 5 s, 10 s) up to 3
  attempts, then `failed` with `last_error` and a manual **Retry** action. A crash while `sending` is recovered after
  lease expiry; duplicate delivery is possible if the provider accepted the message before the crash.
- **Secrets**: configs hold env var names only. Tokens/secrets are read from the environment at verification/delivery
  time and never stored in the database or exposed in API responses.
- **Egress**: outbound HTTP goes only to the configured `api_base` (Slack/Feishu) or webhook `send_url`.
  Agents still have no network tools.

## Providers

### Mock (offline simulator)

```sh
curl -s -X POST localhost:8787/api/v1/channels -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"Support room","provider":"mock","config":{}}'
curl -s -X POST localhost:8787/api/v1/channels/$CHANNEL/simulate-inbound -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"conversation_id":"C_OPS","sender_name":"Alice","body":"hello","mentions":[]}'
```

The **Channels** page has a full simulator: send from an unknown conversation to see a candidate appear, create and
activate a membership, send a mentioned message (try a prompt-injection line), watch the inbox row become `queued` →
`replied` and the outbox row become `sent` (mock adapter assigns `mock_…` external ids). `simulate-inbound` is rejected
for non-mock channels.

### Slack

Config (all optional, defaults shown): `signing_secret_env=SLACK_SIGNING_SECRET`, `bot_token_env=SLACK_BOT_TOKEN`,
`api_base=https://slack.com/api`.

1. Create a Slack app with an Events API Request URL: `https://<your-host>/api/v1/channels/<channel_id>/events`.
   Subscribe to `message.channels` / `message.groups` / `message.im`.
2. Set env `SLACK_SIGNING_SECRET` (Basic Information → App Credentials) and `SLACK_BOT_TOKEN` (Bot token with
   `chat:write`). Restart Guildhouse.
3. Create the channel in Guildhouse, add each agent's **Slack bot user id** (`U…`) as an `Address`, create a
   **paused** membership for the conversation id (`C…` / `D…`), review, then activate. New memberships are paused
   **before** the first message.
4. Enable the Events API URL in Slack; URL verification answers with the `challenge` automatically.

- Ingress checks `X-Slack-Signature` (`v0=<hmac_sha256(secret, "v0:<ts>:<raw_body>")>`) and rejects timestamps older
  than 5 minutes. Bot messages and non-message events are acknowledged and ignored.
- Text is cleaned (`<@U123|name>` → `@name` / `@U123`); structured mentions become `mentions`. DM (`channel_type=im`)
  is treated as direct. `thread_ts` is stored and used for threaded replies.
- Egress uses `chat.postMessage` with the bot token; replies go into the original thread
  (`thread_ts` = stored `thread_ts` or the original message ts). Response `ok` + `ts` → outbox `sent`.
- `POST /api/v1/channels/{id}/events` accepts up to 256 KB and replies within the 3 s Slack window (ingest is a local
  transaction).

### Feishu / Lark

Config (optional, defaults shown): `verification_token_env=FEISHU_VERIFICATION_TOKEN`,
`app_id_env=FEISHU_APP_ID`, `app_secret_env=FEISHU_APP_SECRET`, `api_base=https://open.feishu.cn`.

1. In the Feishu developer console create a custom app, enable the **bot** capability and the
   `im.message.receive_v1` event subscription; set the Request URL to
   `https://<your-host>/api/v1/channels/<channel_id>/events`.
2. Use **verification token** mode (Encrypt Key disabled): configure `FEISHU_VERIFICATION_TOKEN` (Event Subscriptions →
   Verification Token), `FEISHU_APP_ID`, `FEISHU_APP_SECRET` (Credentials & Basic Info). Restart Guildhouse.
3. Create the channel in Guildhouse, add each agent's bot `open_id` (`ou_…`) as an `Address`, create a paused
   membership for the `chat_id` (`oc_…`), review, then activate.

- Ingress verifies the verification token (constant-time), answers `url_verification` challenges, ignores app/bot
  senders and non-message events. `message.content` JSON text is parsed; `@_user_1` mention keys are replaced with
  names, and mention `open_id`s become `mentions`. `chat_type=p2p` is direct.
- Egress obtains/caches a `tenant_access_token`, then replies to the original message with
  `POST /open-apis/im/v1/messages/{message_id}/reply` (or sends to the chat for proactive messages). Feishu returns the
  new `message_id`, stored as `feishu:<id>`.
- **Limitation**: encrypted events (Encrypt Key / AES) are not implemented in v0.2 channel support — use verification
  token mode. Group reply threading uses Feishu's reply API on the inbound `message_id` (threads are represented by
  replies to the original message).

### Webhook bridge (generic / Parall-style)

Config: `send_url` (required http/https), `secret_env` (default `GUILDHOUSE_WEBHOOK_SECRET`).

- Inbound: `POST /api/v1/channels/{id}/events` with `X-Guildhouse-Signature: sha256=<hex hmac_sha256(secret, raw_body)>`
  and JSON
  `{"external_message_id","conversation_id","body","display_name"?,"conversation_kind"?,"sender_id"?,"sender_name"?,"mentions"?,"thread_id"?}`.
- Outbound: Guildhouse POSTs
  `{"conversation_id","text","thread_id","reply_to","outbox_id"}` to `send_url` with the same signature header and
  `X-Guildhouse-Delivery: <outbox_id>`. The bridge replies with `{"external_message_id": "..."}` (or `id`).
- Use this to connect a custom gateway or chat system without adding a new adapter.

## Outbox lifecycle

- Worker loop ticks every 0.3 s: recover expired leases → claim up to 5 due rows → send via adapter outside any
  transaction → mark `sent` (fenced on lease owner) or schedule a retry.
- Backoff: `retry_base_s * 2^(attempts-1)`. Max 3 attempts. Manual retry resets `attempts` to 0.
- Inbox rows move to `replied` as soon as the outbox row is queued; the row keeps `outbox_id` / `run_id` links.

## API surface

| Method & path | Auth | Purpose |
|---|---|---|
| `GET/POST /api/v1/channels` | owner | List / create channels (`name`, `provider`, `config`) |
| `GET/PATCH/DELETE /api/v1/channels/{id}` | owner | Inspect / update / delete |
| `GET/POST /api/v1/channels/{id}/addresses`, `DELETE …/{agent}` | owner | Manage agent external identities |
| `GET /api/v1/channels/{id}/candidates` | owner | Conversations seen without membership |
| `POST /api/v1/channels/{id}/simulate-inbound` | owner | Mock-only simulator |
| `POST /api/v1/channels/{id}/events` | provider verification | Public provider ingress (Slack/Feishu/webhook) |
| `GET /api/v1/channels/{id}/inbox`, `…/outbox` | owner | Recent inbox / outbox rows |
| `POST /api/v1/outbox/{id}/retry` | owner | Retry a failed outbox row |
| `GET /api/v1/memberships?channel_id=`, `POST /api/v1/memberships` | owner | List / create memberships (created paused) |
| `GET/PATCH/DELETE /api/v1/memberships/{id}` | owner | Inspect / update policies, agent, status / delete |
| `POST /api/v1/memberships/{id}/send` | owner | Proactive outbound (requires `outbound_policy=proactive`) |

The **Channels** page in the WebUI drives all of this: channel cards, new-channel form with provider-specific env-var
fields, membership editor with candidate prefill, address book, mock simulator, and live inbox/outbox lists with retry.

## Limits & non-goals (v0.2 channels)

- One active membership per conversation (channel, conversation id) — a group delegates to one Interface Agent, which
  can use delegation/topics internally.
- No attachment/media handling: text only. No message editing/deletion sync. No candidate auto-discovery API beyond
  inbound events.
- No Slack Socket Mode or Feishu long-connection mode (public HTTPS event ingress is required, or put a forwarder in
  front). No Feishu encrypted events. No Parall-specific adapter (use the webhook bridge).
- Single-process worker: outbox delivery is at-least-once, not exactly-once.
