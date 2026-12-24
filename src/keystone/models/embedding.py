"""Embeddings: from a model server under `models:`, or any LangChain has."""

from __future__ import annotations

from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_openai import OpenAIEmbeddings

from keystone.core.errors import ConfigError
from keystone.core.plugins import ImplSpec, build_impl
from keystone.models import ConfiguredModels, ModelProvider

AT_ONCE = 32
"""Texts sent in one request."""


def embeddings_for(named: str | ImplSpec, models: ModelProvider) -> Embeddings:
    if isinstance(named, ImplSpec):
        made = build_impl(named)
        if not isinstance(made, Embeddings):
            raise ConfigError(f"embeddings: {named.impl} is no LangChain Embeddings")
        return made
    config = models.config(named) if isinstance(models, ConfiguredModels) else None
    if config is None:
        raise ConfigError(f"embeddings: there is no model '{named}'", fix="name one of your `models:`")
    if config.provider != "openai":
        other = init_embeddings(config.model, provider=config.provider, **config.params)
        assert isinstance(other, Embeddings)
        return other
    # `check_embedding_ctx_length`: off, texts go out as they are; on, as token numbers only OpenAI's own server reads
    own = {"check_embedding_ctx_length": False} if config.is_local else {}
    settings = {"model": config.model, "base_url": config.base_url, "api_key": config.api_key, "chunk_size": AT_ONCE,
                "timeout": config.timeout, "max_retries": config.retries, **own, **config.params}
    return OpenAIEmbeddings.model_validate(settings)
