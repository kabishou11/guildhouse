from __future__ import annotations

import asyncio
import copy
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from .base import BaseProvider, DeltaFn, LLMResponse, ProviderError, ToolCall, estimate_usage


@dataclass
class MockTurn:
    text: str = ""
    tool_calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


ScriptFn = Callable[[list[dict[str, Any]], list[str]], MockTurn | Awaitable[MockTurn]]


class MockProvider(BaseProvider):
    """Deterministic offline provider used by `guild demo`, `guild prove` and tests.

    A script is addressed by model string ``mock/<script>`` and receives the
    exact messages and tool names sent to a real model. Every request is recorded
    in ``self.calls`` so tests can assert on what the model actually saw.
    """

    def __init__(self, scripts: dict[str, ScriptFn] | None = None):
        self.scripts: dict[str, ScriptFn] = dict(scripts or {})
        self.calls: list[dict[str, Any]] = []

    async def _respond(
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
        calls: list[ToolCall] = []
        for name, args in result.tool_calls:
            if not isinstance(args, dict):
                raise ProviderError("mock tool arguments must be a dict")
            calls.append(ToolCall(name=name, arguments=args, id=None))
        usage = estimate_usage(messages, tools, result.text, calls)
        return LLMResponse(
            text=result.text,
            tool_calls=calls,
            usage=usage,
            stop_reason="tool_calls" if calls else "stop",
        )

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> LLMResponse:
        return await self._respond(model, messages, tools, max_output_tokens)

    async def complete_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
        on_text: DeltaFn,
    ) -> LLMResponse:
        """Deterministic streaming: the scripted answer arrives in small chunks."""
        response = await self._respond(model, messages, tools, max_output_tokens)
        for i in range(0, len(response.text), 24):
            on_text(response.text[i : i + 24])
            await asyncio.sleep(0)
        return response
