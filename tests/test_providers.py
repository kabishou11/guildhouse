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
