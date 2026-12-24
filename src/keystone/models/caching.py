"""Prompt caching for models that cache only what is marked: Claude, straight from Anthropic, over a gateway that speaks
its API, or on Bedrock. Others (OpenAI, Gemini, vLLM) cache by themselves and are sent nothing.

The marks are LangChain's own: one after the instructions, one after the tools, one on the last message. That fits how
a prompt grows here: only at its end, so each call reads what the call before it wrote. An event that clears old results
changes the prompt early on; the next call then reads the instructions and tools from the cache and writes the rest
anew.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from importlib import import_module
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse

from keystone.models.config import CacheFor, ModelConfig

MARKED_BY = {"langchain_anthropic": "AnthropicPromptCachingMiddleware",
             "langchain_aws": "BedrockPromptCachingMiddleware"}
"""By the package a model's class comes from, what marks its prompts. The first that fits: a model of `langchain_aws`
that is built on Anthropic's is marked as one of theirs."""
PROVIDERS = frozenset({"anthropic", "anthropic_bedrock", "bedrock", "bedrock_converse"})


def is_marked(config: ModelConfig | None) -> bool:
    """Whether this model's prompts are marked, so that what goes into its cache is billed apart."""
    return config is not None and config.cache != "off" and config.provider in PROVIDERS


class PromptCaching(AgentMiddleware):
    """Marks each call to a model that needs it. A request that says itself how it is cached stays as it is."""

    def __init__(self, keep: CacheFor = "5m") -> None:
        super().__init__()
        self.keep = keep
        self._marking: dict[str, Any] = {}

    def _marks(self, request: ModelRequest) -> Any:
        from_packages = {c.__module__.partition(".")[0] for c in type(request.model).__mro__}
        package = next((p for p in MARKED_BY if p in from_packages), None)
        if self.keep == "off" or package is None or "cache_control" in request.model_settings:
            return None
        if package not in self._marking:
            made = getattr(import_module(f"{package}.middleware.prompt_caching"), MARKED_BY[package])
            self._marking[package] = made(ttl=self.keep, unsupported_model_behavior="ignore")
        return self._marking[package]

    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> Any:
        marks = self._marks(request)
        return marks.wrap_model_call(request, handler) if marks else handler(request)

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        marks = self._marks(request)
        return await (marks.awrap_model_call(request, handler) if marks else handler(request))
