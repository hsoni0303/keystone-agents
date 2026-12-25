"""What model calls cost: the tokens of each, as LangChain tells of them, and their price as `models:` gives it. One
`Meter` counts for a whole run, whoever makes the call: a member, the router, a judge, an advisor."""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from contextvars import ContextVar
from typing import Any, Protocol
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult
from langchain_core.tracers.context import register_configure_hook
from pydantic import BaseModel, Field

from keystone.core.tokens import estimate, message_text
from keystone.models.caching import is_marked
from keystone.models.config import Price

CONFIGURED_AS = "keystone_model"
"""In a model's `metadata`: its name under `models:`."""
A_MILLION = 1_000_000


class Used(BaseModel):
    """Tokens, and what they cost where their model has a price."""

    read: int = 0
    """All of the prompt, what came from a cache or went into one among it."""
    cached: int = 0
    stored: int = 0
    """Written into the provider's cache, where that is billed apart."""
    written: int = 0
    """All of the reply, its reasoning among it."""
    reasoning: int = 0
    cost: float = 0.0

    @property
    def tokens(self) -> int:
        return self.read + self.written

    def __add__(self, other: Used) -> Used:
        return Used(**{name: getattr(self, name) + getattr(other, name) for name in Used.model_fields})

    def __sub__(self, other: Used) -> Used:
        return Used(**{name: getattr(self, name) - getattr(other, name) for name in Used.model_fields})

    def at(self, price: Price | None) -> Used:
        """The same tokens with what they cost."""
        if price is None:
            return self
        fresh = max(0, self.read - self.cached - self.stored)
        cached, stored = (price.read if p is None else p for p in (price.cached, price.stored))
        return self.model_copy(update={"cost": (fresh * price.read + self.cached * cached + self.stored * stored
                                                + self.written * price.written) / A_MILLION})


class Spent(BaseModel):
    """What a run has used so far, by model."""

    models: dict[str, Used] = Field(default_factory=dict)
    unpriced: list[str] = Field(default_factory=list)
    """Models that were called and have no price: the cost is without theirs."""
    guessed: bool = False
    """Some server didn't say how many tokens a call took: those are counted from the text."""

    @property
    def total(self) -> Used:
        return sum(self.models.values(), Used())

    @property
    def priced(self) -> bool:
        """Whether there is a cost to show."""
        return len(self.unpriced) < len(self.models)


class PriceOf(Protocol):
    """What a model costs. Your own, for prices that depend on more than the model's name: `ks.spending.price_of`."""

    def __call__(self, about: Mapping[str, Any]) -> Price | None:
        """`about`: LangChain's metadata of the call (`ls_provider`, `ls_model_name`), with `keystone_model`, the
        model's name under `models:`."""


def model_named(about: Mapping[str, Any]) -> str:
    return str(about.get(CONFIGURED_AS) or about.get("ls_model_name") or about.get("ls_provider") or "unknown")


class Prices:
    """The prices of `models:`, and `more` by a model's name there or its provider's name for it."""

    def __init__(self, models: Any, more: Mapping[str, Price] | None = None) -> None:
        self._models = models
        self._more = dict(more or {})

    def __call__(self, about: Mapping[str, Any]) -> Price | None:
        named = [str(about[key]) for key in (CONFIGURED_AS, "ls_model_name") if about.get(key)]
        given = next((self._more[name] for name in named if name in self._more), None)
        return given or self._configured(named[0] if named else None)

    def _configured(self, name: str | None) -> Price | None:
        config = self._models.config(name) if name and hasattr(self._models, "config") else None
        return config.price if config is not None else None

    def missing(self, names: Iterable[str]) -> list[str]:
        """Which of these models have no price."""
        return sorted({name for name in names if self({CONFIGURED_AS: name}) is None})

    def without_cache(self) -> list[str]:
        """The models of `models:` whose cache is billed apart and whose price doesn't say what it costs."""
        priced = {name: self({CONFIGURED_AS: name}) for name in self._models.names()
                  if hasattr(self._models, "config") and is_marked(self._models.config(name))}
        return [name for name, price in priced.items() if price and None in (price.cached, price.stored)]


def used_by(reply: Any) -> Used | None:
    """The tokens of one reply; None where its server didn't say. Providers name the parts in ways of their own
    (`priority_cache_read`, `ephemeral_1h_input_tokens`), which LangChain passes on."""
    usage = getattr(reply, "usage_metadata", None)
    if not usage:
        return None
    read, wrote = usage.get("input_token_details") or {}, usage.get("output_token_details") or {}
    return Used(
        read=usage["input_tokens"], written=usage["output_tokens"],
        cached=sum(many for part, many in read.items() if part.endswith("cache_read")),
        stored=sum(many for part, many in read.items()
                   if part.endswith("cache_creation") or part.startswith("ephemeral_")),
        reasoning=sum(many for part, many in wrote.items() if part.endswith("reasoning")))


def reply_in(result: LLMResult | None) -> Any:
    """The message a call came back with, if any."""
    batches = result.generations if result is not None else []
    return next((message for batch in batches for g in batch if (message := getattr(g, "message", None))), None)


METER: ContextVar[Meter | None] = ContextVar("keystone_meter", default=None)
register_configure_hook(METER, inheritable=True)


class Meter(BaseCallbackHandler):
    """Adds each model call of a run to `spent`. Set as `METER`, it hears of every call made in the run's tasks, however
    deep (LangChain's own way for its tracers)."""

    run_inline = True

    def __init__(self, spent: Spent, price_of: PriceOf) -> None:
        self.spent = spent
        self.price_of = price_of
        self._open: dict[UUID, tuple[dict[str, Any], int]] = {}
        self._lock = threading.Lock()

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[BaseMessage]], *, run_id: UUID,
                            metadata: dict[str, Any] | None = None, **more: Any) -> None:
        tools = (more.get("invocation_params") or {}).get("tools")
        prompt = sum(estimate(message_text(m)) for batch in messages for m in batch)
        self._open[run_id] = metadata or {}, prompt + (estimate(str(tools)) if tools else 0)

    def on_llm_end(self, response: LLMResult, *, run_id: UUID, **_: Any) -> None:
        self._add(run_id, reply_in(response))

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **more: Any) -> None:
        """A reply that broke off, or that nobody waited for any more, was paid for as far as it came. A call that was
        never answered costs nothing."""
        begun = reply_in(more.get("response"))
        if begun is not None and message_text(begun):
            self._add(run_id, begun)
        self._open.pop(run_id, None)

    def _add(self, run_id: UUID, reply: Any) -> None:
        about, prompt = self._open.pop(run_id, ({}, 0))
        used, name, price = used_by(reply), model_named(about), self.price_of(about)
        with self._lock:
            if used is None:
                self.spent.guessed = True
                used = Used(read=prompt, written=estimate(message_text(reply)))
            self.spent.models[name] = self.spent.models.get(name, Used()) + used.at(price)
            if price is None and name not in self.spent.unpriced:
                self.spent.unpriced.append(name)
