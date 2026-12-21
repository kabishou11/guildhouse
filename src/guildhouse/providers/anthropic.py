from __future__ import annotations

import os
from typing import Any

import httpx

from ..config import ProviderConfig
from .base import BaseProvider, LLMResponse, ProviderError, ToolCall, Usage, message_text


class AnthropicProvider(BaseProvider):
    """Anthropic Messages API adapter (non-streaming v0.1)."""

    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self._client = httpx.AsyncClient(timeout=cfg.timeout_s, transport=transport)

    def _api_key(self) -> str:
        key = os.environ.get(self.cfg.api_key_env, "") if self.cfg.api_key_env else ""
        if not key:
            raise ProviderError(f"environment variable {self.cfg.api_key_env} is not set")
        return key

    def _convert(self, messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        system_parts: list[str] = []
        out: list[dict[str, Any]] = []

        def append_user_blocks(blocks: list[dict[str, Any]]) -> None:
            if not blocks:
                return
            if out and out[-1]["role"] == "user":
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": "user", "content": blocks})

        for msg in messages:
            role = msg.get("role")
            if role == "system":
                system_parts.append(message_text(msg))
            elif role == "user":
                append_user_blocks([{"type": "text", "text": message_text(msg)}])
            elif role == "assistant":
                blocks: list[dict[str, Any]] = []
                text = message_text(msg)
                if text:
                    blocks.append({"type": "text", "text": text})
                for call in msg.get("tool_calls") or []:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call["id"],
                            "name": call["name"],
                            "input": call.get("arguments", {}),
                        }
                    )
                if blocks:
                    out.append({"role": "assistant", "content": blocks})
            elif role == "tool":
                block: dict[str, Any] = {
                    "type": "tool_result",
                    "tool_use_id": msg["tool_call_id"],
                    "content": message_text(msg),
                }
                if msg.get("is_error"):
                    block["is_error"] = True
                append_user_blocks([block])
        return "\n\n".join(p for p in system_parts if p), out

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> LLMResponse:
        system, converted = self._convert(messages)
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_output_tokens,
            "messages": converted,
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [
                {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
            ]
        headers = {
            "x-api-key": self._api_key(),
            "anthropic-version": self.cfg.api_version,
            "Content-Type": "application/json",
        }
        try:
            resp = await self._client.post(f"{self.cfg.base_url}/messages", headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise ProviderError(f"provider request failed: {exc.__class__.__name__}") from exc
        if resp.status_code >= 400:
            raise ProviderError(f"provider HTTP {resp.status_code}: {resp.text[:240]}")
        try:
            data = resp.json()
            content = data.get("content") or []
        except (ValueError, TypeError) as exc:
            raise ProviderError("provider returned an unexpected response shape") from exc
        texts: list[str] = []
        calls: list[ToolCall] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                texts.append(str(block.get("text", "")))
            elif block.get("type") == "tool_use":
                args = block.get("input") or {}
                if not isinstance(args, dict):
                    raise ProviderError("provider returned non-object tool input")
                calls.append(ToolCall(name=str(block.get("name", "")), arguments=args, id=block.get("id")))
        raw_usage = data.get("usage") or {}
        usage = Usage(
            prompt_tokens=int(raw_usage.get("input_tokens") or 0),
            completion_tokens=int(raw_usage.get("output_tokens") or 0),
            cache_read_tokens=int(raw_usage.get("cache_read_input_tokens") or 0),
        )
        return LLMResponse(text="".join(texts), tool_calls=calls, usage=usage, stop_reason=str(data.get("stop_reason") or "end_turn"))

    async def aclose(self) -> None:
        await self._client.aclose()
