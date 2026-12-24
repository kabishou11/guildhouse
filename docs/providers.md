# Providers, models and budgets

A charter's `model` is always `<provider>/<model>`:

- `mock/<script>` — in-process deterministic provider. Scripts are registered by `guild demo`, `guild prove` and tests (`demo-chief`, `demo-scout`, `demo-auditor` are always available when running `serve`/`demo`). Zero keys, zero network.
- `<name>/<model>` — a provider declared in `<data>/guildhouse.toml` under `[providers.<name>]`.

## Configuration

`guild init` writes a commented starter `<data>/guildhouse.toml`. Example:

```toml
[server]
host = "127.0.0.1"
port = 8787
max_concurrent_runs = 4          # global executor slots (queued runs wait)

[providers.openai]               # type "openai" = Chat Completions compatible
type = "openai"
base_url = "https://api.openai.com/v1"
api_key_env = "OPENAI_API_KEY"
timeout_s = 120

[providers.litellm]              # any OpenAI-compatible proxy works the same way
type = "openai"
base_url = "http://127.0.0.1:4000/v1"
api_key_env = "LITELLM_KEY"

[providers.anthropic]
type = "anthropic"
base_url = "https://api.anthropic.com"
api_key_env = "ANTHROPIC_API_KEY"
timeout_s = 120
# api_version = "2023-06-01"     # sent as anthropic-version

[pricing."openai/gpt-4.1-mini"]
input_per_mtok = 0.40
output_per_mtok = 1.60
cache_read_per_mtok = 0.10

[pricing."litellm/deepseek-chat"]
input_per_mtok = 0.27
output_per_mtok = 1.10

[pricing."anthropic/claude-sonnet-4-5"]
input_per_mtok = 3.00
output_per_mtok = 15.00
```

- **Secrets stay in env.** `api_key_env` names an environment variable; its value is read at call time and never stored in SQLite, shown in the UI, or written to events. `/api/v1/config` shows only the variable name and whether it is present.
- **Every real model needs a price entry** keyed by the full `<provider>/<model>` string. Creating or amending a charter with an unpriced model is rejected with a message explaining the pricing block to add. The executor refuses unpriced calls even if the config changed after the charter was written.
- Prices are **USD per million tokens**. Cost = `(prompt_tokens × input + completion_tokens × output + cache_read_tokens × cache_read) / 1_000_000`. `cache_read_per_mtok` defaults to 0. `prompt_tokens` always means **non-cached** input tokens: the OpenAI adapter subtracts `prompt_tokens_details.cached_tokens` from `prompt_tokens` (Anthropic reports `input_tokens` excluding cache reads already), so cached tokens are billed once at the cache-read price.
- Provider `base_url` values are used exactly as given: OpenAI-compatible providers POST to `{base_url}/chat/completions`; Anthropic POSTs to `{base_url}/messages`.

## Message conversion

Internal messages are normalized (`system`, `user`, `assistant` with `tool_calls`, `tool` with `tool_call_id` and
`is_error`).

- **OpenAI-compatible**: assistant tool calls become `tool_calls[].function` with JSON-string arguments; tool results become `role: "tool"`. `max_tokens` is set from the charter's `max_output_tokens`. Usage reads `prompt_tokens`, `completion_tokens` and `prompt_tokens_details.cached_tokens` (or `prompt_cache_hit_tokens`).
- **Anthropic**: system messages are joined into `system`; assistant tool calls become `tool_use` blocks; consecutive tool results are merged into one `user` message of `tool_result` blocks (with `is_error`). Tools use `input_schema`. Usage reads `input_tokens`, `output_tokens`, `cache_read_input_tokens`.

Adapters stream (SSE) by default: OpenAI Chat Completions (`stream_options.include_usage`), Anthropic Messages
(`message_start`/`message_delta` usage) and the mock provider (deterministic 24-char chunks). `guildhouse.toml` can
opt a provider out with `stream = false`, which falls back to one non-streaming request plus a single text callback.
`mock` records every request it receives in memory for tests and `prove`.

Streams that report usage settle budgets on the provider's exact tokens. If an endpoint omits usage chunks, the
engine falls back to its conservative character-based estimate so budgets stay enforceable; the usage ledger row
still comes from the adapter's reported numbers. Failures mid-stream (HTTP errors, invalid chunks, Anthropic
`error` events) raise `ProviderError` and fail the run honestly — no blind retries.

## Errors, timeouts and retries

- Non-2xx responses, network failures, missing API keys and malformed tool-call JSON raise `ProviderError`.
- A provider error ends the run as `failed / provider_error` with a short message (≤ 500 chars). The budget reservation is released; no charge is recorded. **There are no automatic retries** in v0.2 — a retry is a human decision (assign again) so that side effects and spend stay predictable.
- Requests time out after `timeout_s` (per provider). A client-side timeout is treated like any other provider error; the provider may still have processed the request, so treat unexplained call failures as possibly billed.

## Budget reservation with real providers

1. Before dispatch, the executor estimates prompt tokens: `max(ceil(chars / 3), wide_chars) + 24 × messages + 128`. CJK/wide characters count as one token each.
2. It reserves `estimate × input_price + max_output_tokens × output_price` against the tree cap and the per-run charter cap.
3. After the response, the reservation is released and actual usage is charged.
4. If `actual` pushes `spent + reserved` over `cap`, the tree's `stop_flag` is set (`provider_overage`): the current run finalises with `budget_exhausted` and nothing else in that tree is admitted. The overage itself cannot be undone by the engine.

This means budgets are **hard at admission** and **honest at settlement**: a call is never dispatched without a
worst-case fit, and a provider reporting more than reserved stops the tree rather than being hidden. The estimate is
conservative for English/code and reasonable for CJK; it is not a provider tokenizer.

## Mock scripts

`mock/<script>` is resolved from the runtime's script registry. Built-in scripts:

| Script | Behaviour |
|---|---|
| `mock/demo-chief` | Delegates to `scout` + `auditor` in parallel, publishes `review.md`, then answers |
| `mock/demo-scout` | Searches `src`, reads `src/queue.py`, tries to escape with `../outside.txt`, reports |
| `mock/demo-auditor` | Reads `docs/runbook.md` (flags injection), `src/auth.py`, requests approval for `secrets/prod.env`, reports |

`guild prove` registers its own temporary scripts (`s1-lead`, `s5-a`, …). Missing scripts raise `ProviderError` and
fail the run with a clear message.

## Adding a provider

Implement `BaseProvider.complete(model, messages, tools, max_output_tokens) -> LLMResponse` in
`src/guildhouse/providers/`, register its `type` in `ProviderRouter._provider_for`, and document it here. Keep
conversion total (never drop messages silently) and raise `ProviderError` for anything the run should treat as a failed
call.
