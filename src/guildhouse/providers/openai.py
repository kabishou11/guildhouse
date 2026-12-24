from __future__ import annotations

import json
import os
from typing import Any

import httpx

from ..config import ProviderConfig
from .base import BaseProvider, DeltaFn, LLMResponse, ProviderError, ToolCall, Usage, estimate_usage, message_text


class OpenAIProvider(BaseProvider):
    """OpenAI Chat Completions adapter (works with any OpenAI-compatible endpoint)."""

    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._client = httpx.AsyncClient(timeout=cfg.timeout_s, transport=transport)

    def _api_key(self) -> str:
        key = os.environ.get(self.cfg.api_key_env, "") if self.cfg.api_key_env else ""
        if not key:
            raise ProviderError(f"environment variable {self.cfg.api_key_env} is not set")
        return key

    def _convert_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role")
            if role == "assistant":
                item: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
                calls = msg.get("tool_calls") or []
                if calls:
                    item["tool_calls"] = [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {"name": c["name"], "arguments": json.dumps(c.get("arguments", {}), ensure_ascii=False)},
                        }
                        for c in calls
                    ]
                out.append(item)
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": msg["tool_call_id"], "content": message_text(msg)})
            elif role == "system":
                out.append({"role": "system", "content": message_text(msg)})
            else:
                out.append({"role": "user", "content": message_text(msg)})
        return out

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._convert_messages(messages),
            "max_tokens": max_output_tokens,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]
            payload["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {self._api_key()}", "Content-Type": "application/json"}
        try:
            resp = await self._client.post(f"{self.cfg.base_url}/chat/completions", headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise ProviderError(f"provider request failed: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            raise ProviderError(f"provider HTTP {resp.status_code}: {resp.text[:240]}")
        try:
            data = resp.json()
            choice = data["choices"][0]
            message = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("provider returned an unexpected response shape") from exc
        text = message_text(message)
        calls: list[ToolCall] = []
        for raw_call in message.get("tool_calls") or []:
            fn = raw_call.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except (ValueError, TypeError) as exc:
                raise ProviderError(f"provider returned invalid JSON tool arguments for {fn.get('name')!r}") from exc
            if not isinstance(args, dict):
                raise ProviderError("provider returned non-object tool arguments")
            calls.append(ToolCall(name=str(fn.get("name", "")), arguments=args, id=raw_call.get("id")))
        raw_usage = data.get("usage") or {}
        details = raw_usage.get("prompt_tokens_details") or {}
        cache_read = int(details.get("cached_tokens") or raw_usage.get("prompt_cache_hit_tokens") or 0)
        raw_prompt = int(raw_usage.get("prompt_tokens") or 0)
        # OpenAI's prompt_tokens includes cached tokens; normalize to non-cached input
        # tokens so the engine's cost formula never bills cache hits at the full rate.
        uncached_prompt = max(0, raw_prompt - cache_read)
        usage = Usage(
            prompt_tokens=uncached_prompt,
            completion_tokens=int(raw_usage.get("completion_tokens") or 0),
            cache_read_tokens=cache_read,
        )
        return LLMResponse(text=text, tool_calls=calls, usage=usage, stop_reason=str(choice.get("finish_reason") or "stop"))

    async def complete_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
        on_text: DeltaFn,
    ) -> LLMResponse:
        """Stream Chat Completions SSE. Usage comes from the final `include_usage` chunk."""
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._convert_messages(messages),
            "max_tokens": max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                    },
                }
                for t in tools
            ]
            payload["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {self._api_key()}", "Content-Type": "application/json"}
        text_parts: list[str] = []
        fragments: dict[int, dict[str, Any]] = {}
        finish = "stop"
        usage_raw: dict[str, Any] | None = None
        try:
            async with self._client.stream("POST", f"{self.cfg.base_url}/chat/completions", headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", "replace")
                    raise ProviderError(f"provider HTTP {resp.status_code}: {body[:240]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    if raw == "[DONE]":
                        break
                    try:
                        chunk = json.loads(raw)
                    except ValueError as exc:
                        raise ProviderError("provider returned an invalid streaming chunk") from exc
                    if isinstance(chunk.get("usage"), dict):
                        usage_raw = chunk["usage"]
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get("delta") or {}
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        text_parts.append(piece)
                        on_text(piece)
                    for frag in delta.get("tool_calls") or []:
                        index = int(frag.get("index") or 0)
                        slot = fragments.setdefault(index, {"id": None, "name": "", "args": ""})
                        fn = frag.get("function") or {}
                        if frag.get("id"):
                            slot["id"] = frag["id"]
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            slot["args"] += fn["arguments"]
                    if choice.get("finish_reason"):
                        finish = str(choice["finish_reason"])
        except httpx.HTTPError as exc:
            raise ProviderError(f"provider request failed: {exc.__class__.__name__}") from exc
        calls: list[ToolCall] = []
        for index in sorted(fragments):
            slot = fragments[index]
            try:
                args = json.loads(slot["args"] or "{}")
            except (ValueError, TypeError) as exc:
                raise ProviderError(f"provider returned invalid JSON tool arguments for {slot['name']!r}") from exc
            if not isinstance(args, dict):
                raise ProviderError("provider returned non-object tool arguments")
            calls.append(ToolCall(name=str(slot["name"]), arguments=args, id=slot["id"]))
        text = "".join(text_parts)
        if usage_raw is not None:
            details = usage_raw.get("prompt_tokens_details") or {}
            cache_read = int(details.get("cached_tokens") or usage_raw.get("prompt_cache_hit_tokens") or 0)
            raw_prompt = int(usage_raw.get("prompt_tokens") or 0)
            usage = Usage(
                prompt_tokens=max(0, raw_prompt - cache_read),
                completion_tokens=int(usage_raw.get("completion_tokens") or 0),
                cache_read_tokens=cache_read,
            )
        else:
            usage = estimate_usage(messages, tools, text, calls)
        return LLMResponse(text=text, tool_calls=calls, usage=usage, stop_reason=finish)

    async def aclose(self) -> None:
        await self._client.aclose()
