from __future__ import annotations

import json

import httpx
import pytest

from guildhouse.config import ModelPricing, ProviderConfig, ensure_initialized
from guildhouse.providers import ProviderError, ProviderRouter
from guildhouse.providers.anthropic import AnthropicProvider
from guildhouse.providers.mock import MockTurn
from guildhouse.providers.openai import OpenAIProvider


def _msgs():
    return [
        {"role": "system", "content": "You are a reviewer."},
        {"role": "user", "content": "Inspect src/a.py"},
        {
            "role": "assistant",
            "content": "Reading.",
            "tool_calls": [
                {"id": "call_1", "name": "read_file", "arguments": {"path": "src/a.py"}},
                {"id": "call_2", "name": "search_text", "arguments": {"query": "RETRY"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "name": "read_file", "content": "<untrusted>A</untrusted>", "is_error": False},
        {"role": "tool", "tool_call_id": "call_2", "name": "search_text", "content": "<untrusted>B</untrusted>", "is_error": True},
    ]


TOOLS = [
    {"name": "read_file", "description": "Read a file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
]


async def test_openai_adapter_request_and_response(monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.example/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-test"
        body = json.loads(request.content)
        seen.update(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "content": "calling tool",
                            "tool_calls": [
                                {"id": "call_9", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "src/b.py"}'}}
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 40}},
            },
        )

    cfg = ProviderConfig(name="test", type="openai", base_url="https://api.example/v1", api_key_env="TEST_OPENAI_KEY")
    provider = OpenAIProvider(cfg, transport=httpx.MockTransport(handler))
    resp = await provider.complete("gpt-test", _msgs(), TOOLS, 321)
    await provider.aclose()
    assert seen["model"] == "gpt-test" and seen["max_tokens"] == 321 and seen["tool_choice"] == "auto"
    assert seen["tools"][0]["type"] == "function" and seen["tools"][0]["function"]["name"] == "read_file"
    assert seen["messages"][0] == {"role": "system", "content": "You are a reviewer."}
    assistant = seen["messages"][2]
    assert assistant["tool_calls"][0]["function"]["arguments"] == '{"path": "src/a.py"}'
    assert seen["messages"][3] == {"role": "tool", "tool_call_id": "call_1", "content": "<untrusted>A</untrusted>"}
    assert resp.text == "calling tool"
    assert resp.tool_calls[0].name == "read_file" and resp.tool_calls[0].arguments == {"path": "src/b.py"}
    assert resp.tool_calls[0].id == "call_9"
    # prompt_tokens is normalized to non-cached input tokens (100 total - 40 cached)
    assert resp.usage.prompt_tokens == 60 and resp.usage.completion_tokens == 20 and resp.usage.cache_read_tokens == 40


async def test_openai_adapter_errors(monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")
    cfg = ProviderConfig(name="test", type="openai", base_url="https://api.example/v1", api_key_env="TEST_OPENAI_KEY")

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream exploded")

    p = OpenAIProvider(cfg, transport=httpx.MockTransport(handler_500))
    with pytest.raises(ProviderError, match="HTTP 500"):
        await p.complete("m", _msgs(), [], 10)
    await p.aclose()

    def handler_bad_args(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [{"id": "x", "type": "function", "function": {"name": "read_file", "arguments": "{not json"}}]}}]})

    p = OpenAIProvider(cfg, transport=httpx.MockTransport(handler_bad_args))
    with pytest.raises(ProviderError, match="invalid JSON"):
        await p.complete("m", _msgs(), TOOLS, 10)
    await p.aclose()

    monkeypatch.delenv("TEST_OPENAI_KEY", raising=False)
    p = OpenAIProvider(cfg, transport=httpx.MockTransport(handler_500))
    with pytest.raises(ProviderError, match="TEST_OPENAI_KEY"):
        await p.complete("m", _msgs(), [], 10)
    await p.aclose()


async def test_anthropic_adapter_converts_messages_and_parses_tools(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "ak-test")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.anthropic.com/messages"
        assert request.headers["x-api-key"] == "ak-test"
        assert request.headers["anthropic-version"] == "2023-06-01"
        body = json.loads(request.content)
        seen.update(body)
        return httpx.Response(
            200,
            json={
                "stop_reason": "tool_use",
                "content": [
                    {"type": "text", "text": "checking"},
                    {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "src/b.py"}},
                ],
                "usage": {"input_tokens": 50, "output_tokens": 10, "cache_read_input_tokens": 5},
            },
        )

    cfg = ProviderConfig(name="test", type="anthropic", base_url="https://api.anthropic.com", api_key_env="TEST_ANTHROPIC_KEY")
    provider = AnthropicProvider(cfg, transport=httpx.MockTransport(handler))
    resp = await provider.complete("claude-test", _msgs(), TOOLS, 222)
    await provider.aclose()
    assert seen["model"] == "claude-test" and seen["max_tokens"] == 222
    assert seen["system"] == "You are a reviewer."
    roles = [m["role"] for m in seen["messages"]]
    assert roles == ["user", "assistant", "user"], roles
    tool_turn = seen["messages"][2]
    assert [b["type"] for b in tool_turn["content"]] == ["tool_result", "tool_result"]
    assert tool_turn["content"][1]["is_error"] is True
    assert seen["messages"][1]["content"][1] == {"type": "tool_use", "id": "call_1", "name": "read_file", "input": {"path": "src/a.py"}}
    assert seen["tools"][0]["input_schema"]["required"] == ["path"]
    assert resp.text == "checking" and resp.stop_reason == "tool_use"
    assert resp.tool_calls[0].id == "toolu_1" and resp.tool_calls[0].arguments == {"path": "src/b.py"}
    assert resp.usage.prompt_tokens == 50 and resp.usage.completion_tokens == 10 and resp.usage.cache_read_tokens == 5


async def test_anthropic_adapter_http_error(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "ak-test")
    cfg = ProviderConfig(name="test", type="anthropic", base_url="https://api.anthropic.com", api_key_env="TEST_ANTHROPIC_KEY")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"type": "rate_limit_error", "message": "slow down"}})

    p = AnthropicProvider(cfg, transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError, match="HTTP 429"):
        await p.complete("c", _msgs(), TOOLS, 10)
    await p.aclose()


async def test_router_validation_pricing_and_mock(tmp_path, monkeypatch):
    monkeypatch.setenv("ROUTER_KEY", "k")
    cfg = ensure_initialized(tmp_path)
    cfg.providers["fake"] = ProviderConfig(name="fake", type="openai", base_url="https://fake.test/v1", api_key_env="ROUTER_KEY")
    cfg.pricing["fake/model-a"] = ModelPricing(input_per_mtok=1.0, output_per_mtok=2.0, source="test")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "model-a"
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": "routed"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    scripts = {"hello": lambda messages, tools: MockTurn(text="mock says hi", tool_calls=[("read_file", {"path": "src/a.py"})])}
    router = ProviderRouter(cfg, mock_scripts=scripts, transports={"fake": httpx.MockTransport(handler)})
    assert router.validate_model("mock/hello") is None
    assert router.validate_model("nosuch/x") is not None
    assert "no price configured" in (router.validate_model("fake/model-unpriced") or "")
    assert router.validate_model("fake/model-a") is None
    assert router.pricing_for("mock/anything") is not None
    resp = await router.complete("mock/hello", [{"role": "user", "content": "hi"}], TOOLS, 64)
    assert resp.text == "mock says hi" and resp.tool_calls[0].name == "read_file"
    assert router.mock.calls[0]["tools"] == ["read_file"]
    routed = await router.complete("fake/model-a", [{"role": "user", "content": "hi"}], [], 16)
    assert routed.text == "routed"
    with pytest.raises(ProviderError, match="refusing to call unpriced"):
        await router.complete("fake/model-unpriced", [{"role": "user", "content": "hi"}], [], 16)
    with pytest.raises(ProviderError, match="not registered"):
        await router.complete("mock/missing", [{"role": "user", "content": "hi"}], [], 16)
    await router.aclose()


def _sse(chunks: list[dict]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


async def test_mock_provider_streams_in_chunks():
    from guildhouse.providers.mock import MockProvider

    text = "Token stream sentence number one. Token stream sentence number two."
    provider = MockProvider({"s": lambda m, t: MockTurn(text=text)})
    pieces: list[str] = []
    resp = await provider.complete_stream("mock/s", _msgs(), TOOLS, 64, pieces.append)
    await provider.aclose()
    assert "".join(pieces) == text == resp.text
    assert all(len(p) <= 24 for p in pieces) and len(pieces) >= 3
    assert resp.usage.prompt_tokens > 0 and resp.usage.completion_tokens > 0


async def test_openai_streaming_parses_text_tools_and_usage(monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")
    seen: dict = {}

    chunks = [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hel"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"content": "lo "}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"content": "world"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_9", "type": "function", "function": {"name": "read_file", "arguments": '{"pa'}}]}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'th": "src/b.py"}'}}]}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 12, "prompt_tokens_details": {"cached_tokens": 40}}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _sse(chunks)

    cfg = ProviderConfig(name="test", type="openai", base_url="https://api.example/v1", api_key_env="TEST_OPENAI_KEY")
    provider = OpenAIProvider(cfg, transport=httpx.MockTransport(handler))
    pieces: list[str] = []
    resp = await provider.complete_stream("gpt-test", _msgs(), TOOLS, 321, pieces.append)
    await provider.aclose()
    assert seen["stream"] is True and seen["stream_options"] == {"include_usage": True}
    assert pieces == ["Hel", "lo ", "world"] and resp.text == "Hello world"
    assert resp.tool_calls[0].name == "read_file" and resp.tool_calls[0].arguments == {"path": "src/b.py"}
    assert resp.tool_calls[0].id == "call_9"
    assert resp.usage.prompt_tokens == 60 and resp.usage.completion_tokens == 12 and resp.usage.cache_read_tokens == 40
    assert resp.stop_reason == "tool_calls"


async def test_openai_streaming_errors_and_usage_fallback(monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")
    cfg = ProviderConfig(name="test", type="openai", base_url="https://api.example/v1", api_key_env="TEST_OPENAI_KEY")

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream exploded")

    p = OpenAIProvider(cfg, transport=httpx.MockTransport(handler_500))
    with pytest.raises(ProviderError, match="HTTP 500"):
        await p.complete_stream("m", _msgs(), [], 10, lambda piece: None)
    await p.aclose()

    def handler_bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="data: {not json}\n\n", headers={"content-type": "text/event-stream"})

    p = OpenAIProvider(cfg, transport=httpx.MockTransport(handler_bad))
    with pytest.raises(ProviderError, match="invalid streaming chunk"):
        await p.complete_stream("m", _msgs(), [], 10, lambda piece: None)
    await p.aclose()

    no_usage = [
        {"choices": [{"index": 0, "delta": {"content": "answer without usage"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    p = OpenAIProvider(cfg, transport=httpx.MockTransport(lambda r: _sse(no_usage)))
    resp = await p.complete_stream("m", _msgs(), TOOLS, 64, lambda piece: None)
    await p.aclose()
    assert resp.text == "answer without usage"
    assert resp.usage.prompt_tokens > 0 and resp.usage.completion_tokens > 0


async def test_anthropic_streaming_parses_blocks_tools_and_usage(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "ak-test")
    seen: dict = {}

    chunks = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 55, "cache_read_input_tokens": 10}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "read_file"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"path":'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ' "src/a.py"}'}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}},
        {"type": "message_stop"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _sse(chunks)

    cfg = ProviderConfig(name="test", type="anthropic", base_url="https://api.anthropic.com", api_key_env="TEST_ANTHROPIC_KEY")
    provider = AnthropicProvider(cfg, transport=httpx.MockTransport(handler))
    pieces: list[str] = []
    resp = await provider.complete_stream("claude-test", _msgs(), TOOLS, 321, pieces.append)
    await provider.aclose()
    assert seen["stream"] is True and seen["max_tokens"] == 321 and seen["tools"][0]["name"] == "read_file"
    assert pieces == ["Hel", "lo"] and resp.text == "Hello"
    assert resp.tool_calls[0].name == "read_file" and resp.tool_calls[0].arguments == {"path": "src/a.py"}
    assert resp.tool_calls[0].id == "toolu_1"
    assert resp.usage.prompt_tokens == 55 and resp.usage.completion_tokens == 7 and resp.usage.cache_read_tokens == 10
    assert resp.stop_reason == "tool_use"


async def test_anthropic_streaming_error_event(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "ak-test")
    cfg = ProviderConfig(name="test", type="anthropic", base_url="https://api.anthropic.com", api_key_env="TEST_ANTHROPIC_KEY")
    chunks = [{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]
    provider = AnthropicProvider(cfg, transport=httpx.MockTransport(lambda r: _sse(chunks)))
    with pytest.raises(ProviderError, match="provider stream error"):
        await provider.complete_stream("m", _msgs(), [], 10, lambda piece: None)
    await provider.aclose()


async def test_router_stream_opt_out_uses_non_streaming_call(monkeypatch):
    monkeypatch.setenv("TEST_OPENAI_KEY", "sk-test")
    import tempfile
    from pathlib import Path

    from guildhouse.config import ensure_initialized
    from guildhouse.providers import ProviderRouter

    data = Path(tempfile.mkdtemp(prefix="guildhouse-router-"))
    cfg = ensure_initialized(data)
    cfg.providers["test"] = ProviderConfig(name="test", type="openai", base_url="https://api.example/v1", api_key_env="TEST_OPENAI_KEY", stream=False)
    cfg.pricing["test/m"] = ModelPricing(input_per_mtok=1.0, output_per_mtok=1.0)

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": "fallback answer"}}], "usage": {"prompt_tokens": 30, "completion_tokens": 6}},
        )

    router = ProviderRouter(cfg, transports={"test": httpx.MockTransport(handler)})
    pieces: list[str] = []
    resp = await router.complete_stream("test/m", _msgs(), [], 64, pieces.append)
    await router.aclose()
    assert "stream" not in seen and seen["max_tokens"] == 64
    assert pieces == ["fallback answer"] and resp.text == "fallback answer"
    assert resp.usage.prompt_tokens == 30 and resp.usage.completion_tokens == 6
    import shutil

    shutil.rmtree(data, ignore_errors=True)


async def test_router_mock_path_streams(monkeypatch):
    from guildhouse.providers import ProviderRouter

    router = ProviderRouter(None, mock_scripts={"s": lambda m, t: MockTurn(text="mock streams too")})
    pieces: list[str] = []
    resp = await router.complete_stream("mock/s", _msgs(), [], 64, pieces.append)
    await router.aclose()
    assert "".join(pieces) == "mock streams too" == resp.text
