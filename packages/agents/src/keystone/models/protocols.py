"""What the rest of keystone needs from models. Replace `ModelProvider` to choose models your own way (per tenant,
per user, from a router)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from langchain_core.language_models import BaseChatModel

from keystone.core.principal import Effort


@runtime_checkable
class ModelProvider(Protocol):
    def get(self, name: str | None = None, effort: Effort | None = None) -> BaseChatModel:
        """The chat model called `name` (the default when None), set for `effort`."""
        ...

    def context_tokens(self, name: str | None = None) -> int:
        """The model's context window in tokens."""
        ...

    def names(self) -> list[str]: ...
