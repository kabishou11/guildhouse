from __future__ import annotations

import json
import os
from typing import Any

import httpx

from ..config import ProviderConfig
from .base import BaseProvider, LLMResponse, ProviderError, ToolCall, Usage, message_text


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

    async def aclose(self) -> None:
        await self._client.aclose()
