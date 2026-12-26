"""The default model provider: builds chat models from `models:` config through LangChain's `init_chat_model`, or
uses chat model objects given directly."""

from __future__ import annotations

import logging
import math
import threading
import time
from contextlib import suppress
from dataclasses import replace
from typing import Any

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

from keystone.core.errors import NotFoundError
from keystone.core.http import bearer
from keystone.core.principal import Effort
from keystone.core.tokens import DEFAULT_CONTEXT_TOKENS
from keystone.models.calling import ModelCalls
from keystone.models.config import ModelConfig
from keystone.models.health import Health
from keystone.models.load import busy_check
from keystone.models.protocols import ModelProvider
from keystone.models.queue import ModelQueue
from keystone.models.reasoning import LocalChatOpenAI
from keystone.models.spending import CONFIGURED_AS

log = logging.getLogger("keystone.models")

WINDOW_RETRY_S = 300
"""A server that didn't say how large its window is, is asked again after so long."""


def build_model(config: ModelConfig, effort: Effort | None = None) -> BaseChatModel:
    """A chat model from its config, with the parameters for `effort` (or the config's own effort) applied."""
    kwargs: dict[str, Any] = dict(config.params)
    if config.base_url:
        kwargs["base_url"] = config.base_url
    if config.api_key is not None:
        kwargs["api_key"] = config.api_key.get_secret_value()
    elif config.provider == "openai" and config.base_url:
        kwargs["api_key"] = "not-needed"
    if config.temperature is not None:
        kwargs["temperature"] = config.temperature
    if config.max_tokens is not None:
        kwargs["max_tokens"] = config.max_tokens
    kwargs["timeout"] = config.timeout
    kwargs.setdefault("max_retries", 0)  # `ModelCalls` asks again: two layers of retries would multiply
    chosen = effort or config.effort
    if chosen and chosen in config.effort_params:
        kwargs.update(config.effort_params[chosen])
    if config.is_local and config.provider == "openai":
        # streamed underneath, so `timeout` is about silence and not about how long the model may think
        streamed = {"streaming": True, "stream_usage": True, "require_finish_signal": True,
                    "stream_chunk_timeout": config.timeout}
        return LocalChatOpenAI(model=config.model, keep_reasoning=config.reasoning == "keep", stall=config.stall,
                               **{**streamed, **kwargs})
    return init_chat_model(config.model, model_provider=config.provider, **kwargs)  # type: ignore[no-any-return]


def probe_context_tokens(config: ModelConfig, timeout: float = 5.0) -> int | None:
    """The context window an OpenAI-compatible server reports for the model (vLLM's `max_model_len`)."""
    if not config.base_url:
        return None
    try:
        response = httpx.get(config.base_url.rstrip("/") + "/models", timeout=timeout,
                             headers=bearer(config.api_key))
        for entry in response.json().get("data", []):
            if entry.get("id") == config.model and isinstance(entry.get("max_model_len"), int):
                return int(entry["max_model_len"])
    except (httpx.HTTPError, ValueError):
        log.debug("could not read the context window of %s", config.model)
    return None


def calls_for(models: ModelProvider, name: str | None = None, queue: ModelQueue | None = None, *,
              queued: bool = True) -> ModelCalls:
    """How calls to one model are made, whatever provides it (`queue`: one given for every model)."""
    if isinstance(models, ConfiguredModels):
        return models.calls(name, queue, queued=queued)
    return ModelCalls(queue if queued else None, window=lambda: models.context_tokens(name))


def _known_as(name: str, model: BaseChatModel) -> BaseChatModel:
    model.metadata = {CONFIGURED_AS: name, **(model.metadata or {})}
    return model


class ConfiguredModels:
    """Models by name from config. A value may be a `ModelConfig`, its dict, or a ready `BaseChatModel`. Each model has
    its name here in its `metadata`, so whoever hears of a call knows which one it was."""

    def __init__(self, models: dict[str, ModelConfig | dict[str, Any] | BaseChatModel], default: str | None = None):
        self._configs: dict[str, ModelConfig] = {}
        self._ready: dict[tuple[str, Effort | None], BaseChatModel] = {}
        self._windows: dict[str, tuple[int, float]] = {}
        self._queues: dict[str, ModelQueue] = {}
        self._health: dict[str, Health] = {}
        self._lock = threading.Lock()
        for name, value in models.items():
            if isinstance(value, BaseChatModel):
                self._ready[(name, None)] = _known_as(name, value)
            else:
                self._configs[name] = value if isinstance(value, ModelConfig) else ModelConfig.model_validate(value)
        self.default = default or next(iter(models), None)

    def names(self) -> list[str]:
        return sorted({*self._configs, *(n for n, _ in self._ready)})

    def config(self, name: str | None = None) -> ModelConfig | None:
        return self._configs.get(name or self.default or "")

    def queue(self, name: str | None = None) -> ModelQueue | None:
        """The queue of the server this model is on; None for a model given as an object."""
        config = self.config(name)
        if config is None:
            return None
        server = config.base_url or config.provider
        with self._lock:
            if server not in self._queues:
                here = [c for c in self._configs.values() if (c.base_url or c.provider) == server]
                busy = busy_check(config.base_url, min(c.busy_at for c in here), config.load_label) \
                    if config.is_local and config.base_url else None
                self._queues[server] = ModelQueue(min(c.max_in_flight for c in here), busy=busy,
                                                  when_busy=min(c.when_busy for c in here) if busy else None,
                                                  beside_talk=min(beside) if (beside := [
                                                      c.beside_talk for c in here if c.beside_talk]) else None)
            return self._queues[server]

    def health(self, name: str | None = None) -> Health | None:
        """Whether this model's server answers; None for a hosted model or one given as an object."""
        config = self.config(name)
        if config is None or not config.is_local or not config.base_url:
            return None
        with self._lock:
            return self._health.setdefault(config.base_url, Health(config.base_url))

    def calls(self, name: str | None = None, queue: ModelQueue | None = None, *, queued: bool = True) -> ModelCalls:
        """How calls to this model are made: through `queue`, else its own server's."""
        config = self.config(name)
        waits = (queue or self.queue(name)) if queued else None
        calls = ModelCalls(waits, window=lambda: self.context_tokens(name))
        return replace(calls, retries=config.retries, priority=config.priority) if config else calls

    def get(self, name: str | None = None, effort: Effort | None = None) -> BaseChatModel:
        key = name or self.default
        if key is None:
            raise NotFoundError("no models are configured", fix="add a model under `models:`")
        with self._lock:
            if (key, effort) in self._ready:
                return self._ready[(key, effort)]
            if (key, None) in self._ready and key not in self._configs:
                return self._ready[(key, None)]
            if key not in self._configs:
                raise NotFoundError(f"no model named '{key}' (known: {', '.join(self.names())})")
            model = _known_as(key, build_model(self._configs[key], effort))
            self._ready[(key, effort)] = model
            return model

    def _in_profile(self, name: str | None) -> int | None:
        """The window LangChain knows of a provider's own model. One that can't be built says so where it is used."""
        with suppress(Exception):
            return (self.get(name).profile or {}).get("max_input_tokens")
        return None

    def context_tokens(self, name: str | None = None) -> int:
        key = name or self.default or ""
        window, until = self._windows.get(key, (0, 0.0))
        if window and time.monotonic() < until:
            return window
        config = self._configs.get(key)
        known: int | None = None
        if config is not None:
            known = config.context_tokens if isinstance(config.context_tokens, int) else probe_context_tokens(config)
        if known is None and (config is None or not config.base_url):
            known = self._in_profile(name)
        if config is not None and known is None and not window:
            log.warning("how much %s reads at once is not known: %s tokens are assumed. If it is more, set "
                        "models.%s.context_tokens", config.model, f"{DEFAULT_CONTEXT_TOKENS:,}", key)
        # a server that couldn't say (starting up, busy) is asked again; the default holds meanwhile
        self._windows[key] = (known or DEFAULT_CONTEXT_TOKENS, math.inf if known else time.monotonic() + WINDOW_RETRY_S)
        return self._windows[key][0]
