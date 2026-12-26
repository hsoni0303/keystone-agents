"""`models:` in keystone.yaml: named chat models."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr

from keystone.core.principal import Effort
from keystone.core.settings import Off
from keystone.core.strict import Strict

Priority = Literal["talking", "interactive", "thread", "background"]
CacheFor = Annotated[Literal["5m", "1h", "off"], Off]


class Price(Strict):
    """What a model costs for a million tokens, in the currency of `spending.currency` or the pack's."""

    read: float = Field(ge=0, description="a million tokens of what it is given")
    cached: float | None = Field(default=None, ge=0, description=(
        "of those, a million its cache held (default: as read)"))
    stored: float | None = Field(default=None, ge=0, description=(
        "of those, a million written into its cache, where the provider bills that apart (default: as read)"))
    written: float = Field(ge=0, description="a million tokens of what it writes, its reasoning among them")


class ModelConfig(Strict):
    """One named model. `provider` is any `init_chat_model` provider (openai, anthropic, ollama, …); an
    OpenAI-compatible server (vLLM, llama.cpp, LM Studio) is `provider: openai` with its `base_url`."""

    provider: str = Field(default="openai", description="any provider `init_chat_model` knows")
    model: str = Field(description="the name the provider or server gives it")
    base_url: str | None = Field(default=None, description="your own server's address")
    api_key: SecretStr | None = Field(default=None, description="the key (use env:NAME, never the key)")
    temperature: float | None = Field(default=None, description="default: the provider's")
    max_tokens: int | None = Field(default=None, description="longest reply (default: the provider's)")
    timeout: float = Field(default=300, description=(
        "seconds without any sign of the server before a call fails; a local model's reply may take longer as a whole"))
    stall: float | None = Field(default=300, gt=0, description=(
        "seconds a reply that has begun may say nothing before it is given up and asked again (local models)"))
    retries: int = Field(default=2, ge=0, description=(
        "how often a call is asked again when the server can't be reached or is busy"))
    max_in_flight: int = Field(default=48, ge=1, description=(
        "calls at once to this model's server; models on one server share its queue"))
    when_busy: int = Field(default=16, ge=1, description=(
        "calls at once while the server is busy or doesn't say (a server of your own; others are never asked)"))
    beside_talk: int | None = Field(default=None, ge=1, description=(
        "calls at once of all other work while somebody talks with an agent, so that they hear it soon (default: no "
        "limit of its own; what is spoken goes first in any case)"))
    busy_at: int = Field(default=48, ge=1, description=(
        "requests running on the server, anyone's, from which it counts as busy"))
    load_label: str | None = Field(default=None, description=(
        "text that marks this model's lines in the server's `/metrics`, where one address serves several models"))
    reasoning: Literal["keep", "drop"] = Field(default="keep", description=(
        "send the model its own reasoning again within a question, or drop it"))
    effort: Effort | None = Field(default=None, description="how hard it thinks when the agent doesn't say")
    effort_params: dict[Effort, dict[str, Any]] = Field(default_factory=dict, description=(
        "what each effort adds to the request, for a server of your own; without it an effort changes nothing there, "
        "and short looks (`low`: the router, the order of what a search found) take as long as an answer"))
    context_tokens: int | Literal["auto"] = Field(default="auto", description="the window; `auto` asks the server")
    adapter: Literal["auto", "local", "none"] = Field(default="auto", description=(
        "the adapter for local models; `auto`: for a server of your own"))
    priority: Priority = Field(default="interactive", description="its place in the queue")
    price: Price | None = Field(default=None, description=(
        "what a million tokens cost; without it tokens are counted and no money is shown"))
    cache: CacheFor = Field(default="5m", description=(
        "how long the provider keeps an agent's prompt between calls, where it keeps only what it is asked to "
        "(Claude): `5m`, `1h` (dearer to write; for teams whose lead waits longer than that) or `off`"))
    params: dict[str, Any] = Field(default_factory=dict, description="more arguments for the LangChain model")

    @property
    def is_local(self) -> bool:
        """An OpenAI-compatible server on our own machines gets the local-model adapter by default."""
        if self.adapter != "auto":
            return self.adapter == "local"
        return self.provider == "openai" and bool(self.base_url) and "api.openai.com" not in (self.base_url or "")


ModelsSection = dict[str, ModelConfig]
