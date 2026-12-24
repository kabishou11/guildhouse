from __future__ import annotations

from typing import Any

from ..config import Config, ModelPricing
from .anthropic import AnthropicProvider
from .base import BaseProvider, DeltaFn, LLMResponse, ProviderError, ToolCall, Usage
from .mock import MockProvider, MockTurn, ScriptFn
from .openai import OpenAIProvider

__all__ = [
    "ProviderRouter",
    "ProviderError",
    "DeltaFn",
    "LLMResponse",
    "ToolCall",
    "Usage",
    "MockProvider",
    "MockTurn",
    "ScriptFn",
    "OpenAIProvider",
    "AnthropicProvider",
]


class ProviderRouter:
    """Resolve ``provider/model`` strings to a provider, price table and call."""

    def __init__(self, config: Config, mock_scripts: dict[str, ScriptFn] | None = None, transports: dict[str, Any] | None = None):
        self.config = config
        self.mock = MockProvider(mock_scripts)
        self._transports = transports or {}
        self._providers: dict[str, BaseProvider] = {}

    def register_mock(self, scripts: dict[str, ScriptFn]) -> None:
        self.mock.scripts.update(scripts)

    def pricing_for(self, model: str) -> ModelPricing | None:
        return self.config.pricing_for(model)

    def validate_model(self, model: str) -> str | None:
        """Return an error string when a charter/assignment could never run."""
        if "/" not in model:
            return "model must look like '<provider>/<model>'"
        provider_name, _model_id = model.split("/", 1)
        if provider_name == "mock":
            return None
        if provider_name not in self.config.providers:
            return f"unknown provider {provider_name!r}; configure [providers.{provider_name}] in guildhouse.toml"
        if self.config.pricing_for(model) is None:
            return (
                f"no price configured for model {model!r}; add [pricing.\"{model}\"] with "
                "input_per_mtok and output_per_mtok so budgets can be enforced"
            )
        return None

    def _provider_for(self, provider_name: str) -> BaseProvider:
        if provider_name in self._providers:
            return self._providers[provider_name]
        pc = self.config.providers.get(provider_name)
        if pc is None:
            raise ProviderError(f"unknown provider {provider_name!r}")
        transport = self._transports.get(provider_name)
        if pc.type == "openai":
            provider: BaseProvider = OpenAIProvider(pc, transport=transport)
        elif pc.type == "anthropic":
            provider = AnthropicProvider(pc, transport=transport)
        else:  # pragma: no cover - config validation prevents this
            raise ProviderError(f"unsupported provider type {pc.type!r}")
        self._providers[provider_name] = provider
        return provider

    async def complete(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
    ) -> LLMResponse:
        provider_name, model_id = model.split("/", 1)
        if provider_name == "mock":
            return await self.mock.complete(model, messages, tools, max_output_tokens)
        if self.config.pricing_for(model) is None:
            raise ProviderError(f"refusing to call unpriced model {model!r}")
        return await self._provider_for(provider_name).complete(model_id, messages, tools, max_output_tokens)

    async def complete_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_output_tokens: int,
        on_text: DeltaFn,
    ) -> LLMResponse:
        """Streaming call. Mock always streams; real providers stream unless `stream = false`."""
        provider_name, model_id = model.split("/", 1)
        if provider_name == "mock":
            return await self.mock.complete_stream(model, messages, tools, max_output_tokens, on_text)
        if self.config.pricing_for(model) is None:
            raise ProviderError(f"refusing to call unpriced model {model!r}")
        pc = self.config.providers.get(provider_name)
        if pc is not None and not pc.stream:
            response = await self._provider_for(provider_name).complete(model_id, messages, tools, max_output_tokens)
            if response.text:
                on_text(response.text)
            return response
        return await self._provider_for(provider_name).complete_stream(model_id, messages, tools, max_output_tokens, on_text)

    async def aclose(self) -> None:
        for provider in self._providers.values():
            await provider.aclose()
        self._providers.clear()
