from __future__ import annotations

import copy
import inspect
import json
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .base import BaseProvider, LLMResponse, ProviderError, ToolCall, Usage


@dataclass
class MockTurn:
    text: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


ScriptFn = Callable[[list[dict[str, Any]], list[str]], MockTurn | Awaitable[MockTurn]]


def _estimate_prompt_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> int:
    chars = 0
    for msg in messages:
        chars += len(str(msg.get("content") or ""))
        for tc in msg.get("tool_calls") or []:
            chars += len(tc.get("name", "")) + len(json.dumps(tc.get("arguments", {}), ensure_ascii=False))
    chars += len(json.dumps(tools, ensure_ascii=False))
    return max(8, chars // 4 + 4 * len(messages) + 8)


class MockProvider(BaseProvider):
    """Deterministic offline provider used by `guild demo`, `guild prove` and tests.

    A script is addressed by model string ``mock/<script>`` and receives the
    exact messages and tool names sent to a real model. Every request is recorded
    in ``self.calls`` so tests can assert on what the model actually saw.
    """

    def __init__(self, scripts: dict[str, ScriptFn] | None = None):
        self.scripts: dict[str, ScriptFn] = dict(scripts or {})
        self.calls: list[dict[str, Any]] = []

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> LLMResponse:
        script_name = model.split("/", 1)[1] if "/" in model else model
        script = self.scripts.get(script_name)
        if script is None:
            raise ProviderError(f"mock script {script_name!r} is not registered")
        tool_names = [t["name"] for t in tools]
        self.calls.append(
            {
                "model": model,
                "messages": copy.deepcopy(messages),
                "tools": list(tool_names),
                "max_output_tokens": max_output_tokens,
            }
        )
        result = script(copy.deepcopy(messages), tool_names)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, MockTurn):
            raise ProviderError(f"mock script {script_name!r} returned an unsupported value")
        completion_chars = len(result.text)
        calls: list[ToolCall] = []
        for name, args in result.tool_calls:
            if not isinstance(args, dict):
                raise ProviderError("mock tool arguments must be a dict")
            completion_chars += len(name) + len(json.dumps(args, ensure_ascii=False))
            calls.append(ToolCall(name=name, arguments=args, id=None))
        usage = Usage(
            prompt_tokens=_estimate_prompt_tokens(messages, tools),
            completion_tokens=max(1, math.ceil(completion_chars / 4)),
            cache_read_tokens=0,
        )
        return LLMResponse(
            text=result.text,
            tool_calls=calls,
            usage=usage,
            stop_reason="tool_calls" if calls else "stop",
        )
