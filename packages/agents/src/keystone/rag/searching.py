"""Finding the entries that answer a question: by words (BM25), by meaning (vectors), the two scores merged by weight,
and a second look at the best by a model. Merging scores beat merging ranks when measured (docs: RAG)."""

from __future__ import annotations

import math
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx
from langchain_core.messages import HumanMessage
from langgraph.constants import TAG_NOSTREAM

from keystone.context.ranking import merged, ranked, words
from keystone.core.fencing import fence
from keystone.core.http import bearer
from keystone.core.plugins import build_impl
from keystone.core.tokens import THINK
from keystone.models import ConfiguredModels, ModelProvider, calls_for
from keystone.rag.config import OrderConfig
from keystone.rag.index import Snapshot

SHOWN_CHARS = 1500
"""Of each passage, to the one that puts them in order."""
ASK = """Below are numbered passages from documents, then a question. Which passages help to answer it?

Reply with their numbers only, the most helpful first, separated by commas: 4, 0, 7. Leave out those that don't help. \
If none helps, reply: none.

{passages}

Question: {question}"""

Orderer = Callable[[str, Sequence[str]], Awaitable[list[int]]]
"""Given a question and texts, the places of those that help, best first."""


def best(snapshot: Snapshot, question: str, vector: Sequence[float] | None, *, meaning: float,
         among: Sequence[int] | None = None) -> list[int]:
    """The places of the entries, best first. Without a `vector` only those that share a word with the question."""
    by_words = snapshot.by_words.scores(words(question))
    if vector is None or snapshot.vectors is None:
        order = ranked(by_words)
    else:
        by_meaning = [math.sumprod(vector, v) for v in snapshot.vectors]
        order = merged(by_words, by_meaning, meaning)
    allowed = None if among is None else set(among)
    return [i for i in order if allowed is None or i in allowed]


def _places(reply: str, count: int) -> list[int]:
    said = [int(n) for n in re.findall(r"\d+", THINK.sub("", reply))]
    return [n for n in dict.fromkeys(said) if n < count]


def orderer(config: OrderConfig, models: ModelProvider) -> Orderer:
    """What takes the second look, as the settings say."""
    if config.impl is not None:
        made: Orderer = build_impl(config.impl)
        return made
    return _scoring(config, models) if config.by == "scoring" else _asking(config, models)


def _asking(config: OrderConfig, models: ModelProvider) -> Orderer:
    calls = calls_for(models, config.model)

    async def order(question: str, texts: Sequence[str]) -> list[int]:
        shown = "\n\n".join(f"[{i}] {t[:SHOWN_CHARS]}" for i, t in enumerate(texts))
        asked = ASK.format(passages=fence(shown, "documents", "passages"), question=question)
        model = models.get(config.model, "low")
        reply = await calls.ask(lambda: model.ainvoke([HumanMessage(asked)], config={"tags": [TAG_NOSTREAM]}))
        return _places(str(reply.text), len(texts))

    return order


def _scoring(config: OrderConfig, models: ModelProvider) -> Orderer:
    named = models.config(config.model) if isinstance(models, ConfiguredModels) else None

    async def order(question: str, texts: Sequence[str]) -> list[int]:
        if named is None or not named.base_url:
            raise ValueError(f"order: `{config.model}` has no base_url to ask for scores")
        async with httpx.AsyncClient(timeout=named.timeout, headers=bearer(named.api_key)) as client:
            answer = await client.post(f"{named.base_url.rstrip('/')}/rerank", json={
                "model": named.model, "query": question, "documents": [t[:SHOWN_CHARS] for t in texts]})
            answer.raise_for_status()
        results: list[dict[str, Any]] = answer.json()["results"]
        return [int(r["index"]) for r in sorted(results, key=lambda r: -float(r["relevance_score"]))]

    return order
