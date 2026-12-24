from __future__ import annotations

import json
import os
from typing import Any

import httpx

from ..config import ProviderConfig
from .base import BaseProvider, DeltaFn, LLMResponse, ProviderError, ToolCall, Usage, estimate_usage, message_text


class AnthropicProvider(BaseProvider):
    """Anthropic Messages API adapter (streaming and non-streaming)."""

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

    async def complete_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
        on_text: DeltaFn,
    ) -> LLMResponse:
        """Stream Messages SSE; usage comes from message_start/message_delta."""
        system, converted = self._convert(messages)
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_output_tokens,
            "messages": converted,
            "stream": True,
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
        blocks: dict[int, dict[str, Any]] = {}
        stop_reason = "end_turn"
        input_tokens = 0
        output_tokens = 0
        cache_read = 0
        try:
            async with self._client.stream("POST", f"{self.cfg.base_url}/messages", headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    body = (await resp.aread()).decode("utf-8", "replace")
                    raise ProviderError(f"provider HTTP {resp.status_code}: {body[:240]}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        event = json.loads(raw)
                    except ValueError as exc:
                        raise ProviderError("provider returned an invalid streaming event") from exc
                    etype = event.get("type")
                    if etype == "message_start":
                        usage = (event.get("message") or {}).get("usage") or {}
                        input_tokens = int(usage.get("input_tokens") or 0)
                        cache_read = int(usage.get("cache_read_input_tokens") or 0)
                    elif etype == "content_block_start":
                        block = event.get("content_block") or {}
                        index = int(event.get("index") or 0)
                        if block.get("type") == "tool_use":
                            blocks[index] = {"kind": "tool", "id": block.get("id"), "name": str(block.get("name", "")), "args": ""}
                        else:
                            blocks[index] = {"kind": "text", "text": ""}
                    elif etype == "content_block_delta":
                        index = int(event.get("index") or 0)
                        delta = event.get("delta") or {}
                        slot = blocks.setdefault(index, {"kind": "text", "text": ""})
                        if delta.get("type") == "text_delta":
                            piece = str(delta.get("text") or "")
                            slot["text"] += piece
                            if piece:
                                on_text(piece)
                        elif delta.get("type") == "input_json_delta":
                            slot["args"] += str(delta.get("partial_json") or "")
                    elif etype == "message_delta":
                        usage = event.get("usage") or {}
                        output_tokens = int(usage.get("output_tokens") or 0)
                        reason = (event.get("delta") or {}).get("stop_reason")
                        if reason:
                            stop_reason = str(reason)
                    elif etype == "error":
                        err = event.get("error") or {}
                        raise ProviderError(f"provider stream error: {str(err.get('message') or err)[:240]}")
        except httpx.HTTPError as exc:
            raise ProviderError(f"provider request failed: {exc.__class__.__name__}") from exc
        texts: list[str] = []
        calls: list[ToolCall] = []
        for index in sorted(blocks):
            slot = blocks[index]
            if slot["kind"] == "text":
                texts.append(slot["text"])
            else:
                try:
                    args = json.loads(slot["args"] or "{}")
                except (ValueError, TypeError) as exc:
                    raise ProviderError(f"provider returned invalid JSON tool input for {slot['name']!r}") from exc
                if not isinstance(args, dict):
                    raise ProviderError("provider returned non-object tool input")
                calls.append(ToolCall(name=slot["name"], arguments=args, id=slot["id"]))
        text = "".join(texts)
        if input_tokens or output_tokens:
            usage = Usage(prompt_tokens=input_tokens, completion_tokens=output_tokens, cache_read_tokens=cache_read)
        else:
            usage = estimate_usage(messages, tools, text, calls)
        return LLMResponse(text=text, tool_calls=calls, usage=usage, stop_reason=stop_reason)

    async def aclose(self) -> None:
        await self._client.aclose()
