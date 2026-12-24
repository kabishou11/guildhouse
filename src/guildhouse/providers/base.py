from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """A model call failed. The run is finalised honestly; nothing is silently retried."""


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ToolCall:
        return cls(name=str(raw.get("name", "")), arguments=dict(raw.get("arguments") or {}), id=raw.get("id"))


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cache_read_tokens: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": int(self.prompt_tokens),
            "completion_tokens": int(self.completion_tokens),
            "cache_read_tokens": int(self.cache_read_tokens),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> Usage:
        raw = raw or {}
        return cls(
            prompt_tokens=int(raw.get("prompt_tokens", 0) or 0),
            completion_tokens=int(raw.get("completion_tokens", 0) or 0),
            cache_read_tokens=int(raw.get("cache_read_tokens", 0) or 0),
        )


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop_reason: str = "stop"

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "tool_calls": [tc.to_dict() for tc in self.tool_calls],
            "usage": self.usage.to_dict(),
            "stop_reason": self.stop_reason,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> LLMResponse:
        return cls(
            text=str(raw.get("text", "") or ""),
            tool_calls=[ToolCall.from_dict(tc) for tc in (raw.get("tool_calls") or [])],
            usage=Usage.from_dict(raw.get("usage")),
            stop_reason=str(raw.get("stop_reason", "stop") or "stop"),
        )


_CJK_RE = re.compile(
    "[\u1100-\u115F\u2E80-\u2EFF\u3000-\u303F\u3040-\u30FF\u3130-\u318F"
    "\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7A3\uF900-\uFAFF\uFE30-\uFE4F\uFF00-\uFF60]"
)


DeltaFn = Callable[[str], None]
"""Receives model text incrementally while a streaming call runs."""


def estimate_usage(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    text: str,
    tool_calls: list[ToolCall],
) -> Usage:
    """Character-based fallback for streams that do not report usage.

    Budgets must stay enforceable even when an endpoint omits usage chunks, so the
    engine falls back to the same conservative estimate the mock provider uses.
    """
    chars = 0
    wide = 0

    def add(text: str) -> None:
        nonlocal chars, wide
        chars += len(text)
        wide += len(_CJK_RE.findall(text))

    for msg in messages:
        add(str(msg.get("content") or ""))
        for tc in msg.get("tool_calls") or []:
            add(tc.get("name", "") + json.dumps(tc.get("arguments", {}), ensure_ascii=False))
    add(json.dumps(tools, ensure_ascii=False))
    prompt_tokens = max(8, wide + (chars - wide) // 4 + 4 * len(messages) + 8)
    completion_chars = len(text or "")
    for tc in tool_calls:
        add(tc.name + json.dumps(tc.arguments, ensure_ascii=False))
    completion_tokens = wide + (completion_chars - wide + 3) // 4
    return Usage(prompt_tokens=prompt_tokens, completion_tokens=max(1, completion_tokens))


class BaseProvider:
    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> LLMResponse:  # pragma: no cover - interface
        raise NotImplementedError

    async def complete_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
        on_text: DeltaFn,
    ) -> LLMResponse:
        """Streaming variant. The default falls back to one non-streaming call."""
        response = await self.complete(model, messages, tools, max_output_tokens)
        if response.text:
            on_text(response.text)
        return response

    async def aclose(self) -> None:
        return None


def message_text(message: dict[str, Any]) -> str:
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return "" if content is None else str(content)
