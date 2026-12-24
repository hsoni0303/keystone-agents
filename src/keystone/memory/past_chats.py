"""The person's earlier questions and answers, found again: `recall_chats` searches them by words and, with
`embeddings`, by meaning. An old answer is held as what it is, words from that day, so a figure in it can only be given
with the day it is from (G16)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import struct
from base64 import b64decode, b64encode
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from langchain_core.embeddings import Embeddings
from langchain_core.tools import BaseTool, StructuredTool

from keystone.context.ranking import BM25, merged, ranked, unit, words
from keystone.core.holding import refused
from keystone.core.looking_back import as_then, written_then
from keystone.core.principal import public_thread
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, with_meta
from keystone.core.views import shortened
from keystone.core.words import phrase
from keystone.documents.showing import Shown
from keystone.memory.config import PastChatsConfig
from keystone.memory.kind import Answered, Item, MemoryKind
from keystone.memory.shelf import Shelf, Value
from keystone.models.embedding import embeddings_for

log = logging.getLogger("keystone.memory")
NAME = "recall_chats"
EMBED_CHARS = 6000
"""Of a question with its answer, what its vector is made from."""


def searched(value: Value) -> str:
    return f"{value['question']}\n{value['answer']}"


def _packed(vector: Sequence[float]) -> str:
    """Of length one, in half precision."""
    return b64encode(struct.pack(f"{len(vector)}e", *unit(vector))).decode()


def _unpacked(text: str) -> tuple[float, ...]:
    raw = b64decode(text)
    return struct.unpack(f"{len(raw) // 2}e", raw)


def order(values: Sequence[Value], question: str, vector: Sequence[float] | None, meaning: float) -> list[int]:
    """The places of what answers a question best, best first. Without a vector, of what shares a word with it."""
    by_words = BM25([words(searched(v)) for v in values]).scores(words(question))
    if vector is None:
        return ranked(by_words)
    by_meaning = [math.sumprod(vector, _unpacked(v["vector"])) if v.get("vector") else 0.0 for v in values]
    return merged(by_words, by_meaning, meaning)


class PastChats(MemoryKind):
    label = phrase("Chats it can look back on")

    def __init__(self, config: PastChatsConfig | None = None) -> None:
        self.config = config or PastChatsConfig()
        self._made: Embeddings | None = None

    @property
    def _by(self) -> str | None:
        """What the vectors are made with, as they remember it."""
        named = self.config.embeddings
        return named if named is None or isinstance(named, str) else named.impl

    def _embeddings(self) -> Embeddings:
        if self._made is None:
            assert self.config.embeddings is not None
            self._made = embeddings_for(self.config.embeddings, self.memory.models)
        return self._made

    async def _embed(self, values: Sequence[Value]) -> None:
        """Each value's vector. When they can't be made it is found by its words, and the next search tries again."""
        missing = [v for v in values if v.get("by") != self._by]
        if self._by is None or not missing:
            return
        try:
            made = await self._embeddings().aembed_documents([searched(v)[:EMBED_CHARS] for v in missing])
        except Exception as exc:
            log.warning("past chats are searched by words only: %s", exc)
            return
        for value, vector in zip(missing, made, strict=True):
            value |= {"vector": _packed(vector), "by": self._by}

    async def keep(self, shelf: Shelf, answered: Sequence[Answered], ctx: RunContext) -> None:
        values: dict[str, Value] = {
            hashlib.sha256(f"{a.thread}#{a.n}".encode()).hexdigest()[:16]: {
                "thread": a.thread, "n": a.n, "question": a.question, "answer": a.answer, "outside": a.outside,
                "at": a.at.isoformat()} for a in answered}
        await self._embed(list(values.values()))
        for key, value in values.items():
            await shelf.put(key, value)
        if self.config.keep_days is not None:
            for key, value in (await shelf.all()).items():
                if value["at"] < self._since(self.config.keep_days):
                    await shelf.drop(key)

    @staticmethod
    def _since(days: int) -> str:
        return (datetime.now(UTC) - timedelta(days=days)).isoformat()

    async def search(self, shelf: Shelf, question: str, *, but: str | None = None, beside: Shelf | None = None
                     ) -> list[Value]:
        """The earlier answers that fit a question best. `but`: not from this chat; `beside`: a shelf to look on too."""
        kept: dict[str, Value] = {}
        for one in [shelf, *([beside] if beside else [])]:
            kept |= await self._current(one, but)
        if not kept:
            return []
        values = list(kept.values())
        found = await asyncio.to_thread(order, values, question, await self._vector(question), self.config.meaning)
        return [values[i] for i in found[:self.config.hits]]

    async def _current(self, shelf: Shelf, but: str | None) -> dict[str, Value]:
        """What a search looks through, each with its vector; one that was missing is kept with the rest."""
        kept = {k: v for k, v in (await shelf.all()).items() if v["thread"] != but
                and (self.config.keep_days is None or v["at"] >= self._since(self.config.keep_days))}
        stale = {k for k, v in kept.items() if v.get("by") != self._by}
        await self._embed(list(kept.values()))
        for key in stale if self._by is not None else ():
            if kept[key].get("by") == self._by:
                await shelf.put(key, kept[key])
        return kept

    async def _vector(self, question: str) -> Sequence[float] | None:
        if self._by is None:
            return None
        try:
            return _unpacked(_packed(await self._embeddings().aembed_query(question)))
        except Exception as exc:
            log.warning("past chats are searched by words only: %s", exc)
            return None

    def _shown(self, ctx: RunContext, value: Value) -> tuple[str, str]:
        """One earlier answer as the agent reads it, and the id it is held under."""
        return written_then(ctx, "chat", datetime.fromisoformat(value["at"]), {
            "question": value["question"], "answer": shortened(value["answer"], self.config.answer_chars)},
            source=NAME, args={"chat": public_thread(value["thread"])})

    async def items(self, shelf: Shelf) -> list[Item]:
        return [Item(id=key, kind=self.name, title=v["question"], text=v["answer"], at=v["at"],
                     chat=public_thread(v["thread"]), source="learned") for key, v in (await shelf.all()).items()]

    def tools(self, *, can_ask: bool) -> Sequence[BaseTool]:
        async def recall_chats(question: str, runtime: Runtime) -> Shown:
            ctx = current(runtime)
            if not await self.memory.may_use(ctx):
                return refused("Not searched: earlier chats are not looked at here (the person switched it off, or the "
                               "chat is incognito). Say so, and answer from the data if you can.")
            own = self.memory.of(ctx)
            found = await self.search(self.memory.shelf(ctx.principal, self.name), question, but=ctx.thread_id,
                                      beside=own.shelf(ctx.principal, self.name) if own.place else None)
            if not found:
                return refused("No earlier chat has it. Say so; don't guess what was said.")
            shown = [self._shown(ctx, value) for value in found]
            return as_then("From the person's earlier chats, the best matches, not all there is.", shown)

        made = StructuredTool.from_function(
            coroutine=recall_chats, name=NAME, response_format="content_and_artifact", description=(
                "Search the person's earlier chats with you, when they refer to one ('what did we find about the "
                "summer programme?', 'the list you gave me last week') or when what they told you before would help. "
                "Ask as a full question with the names in it. Not for this chat's own earlier questions."))
        return [with_meta(made, kind="keystone", holds=True)]
