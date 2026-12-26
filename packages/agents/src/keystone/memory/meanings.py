"""What a word means to the person: "our regulars" are those who came in the last month. Kept on their word only, read
with every question their words touch, and always said to be theirs."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from keystone.context.glossary import GlossaryIndex
from keystone.core.holding import refused
from keystone.core.pack import Term
from keystone.core.principal import public_thread
from keystone.core.run import current
from keystone.core.state import add_own_words
from keystone.core.tooling import Runtime
from keystone.core.words import phrase
from keystone.memory.config import MeaningsConfig
from keystone.memory.figures import meaning_figure
from keystone.memory.kind import Item, MemoryKind, MemoryRefused
from keystone.memory.offering import offer
from keystone.memory.shelf import Shelf, Value, now

ASKS = phrase("Remember this for next time? “{word}” means {means}")
NAME = "remember_meaning"
LONGEST_TERM = 80
"""Characters: more is no word but a sentence."""


def key_of(term: str) -> str:
    """One word has one meaning: the same word again takes its place."""
    plain = " ".join(re.findall(r"\w+", term.casefold()))
    return hashlib.sha256(plain.encode()).hexdigest()[:12]


class Meanings(MemoryKind):
    label = phrase("What your words mean")
    adds = True

    def __init__(self, config: MeaningsConfig | None = None) -> None:
        self.config = config or MeaningsConfig()

    async def load(self, shelf: Shelf) -> list[Term]:
        kept = sorted((await shelf.all()).values(), key=lambda v: v["at"])
        return [Term(term=v["term"], means=v["means"]) for v in kept]

    def terms(self, loaded: Any) -> list[Term]:
        return list(loaded)

    def say(self, loaded: Any, question: str) -> str | None:
        hits = GlossaryIndex(list(loaded)).search(question, self.config.shown)
        if not hits:
            return None
        return ("What the person told you their own words mean. Read the question by these, before any other meaning, "
                "and say in the answer that you did:\n" + "\n".join(f"- {t.term}: {t.means}" for t in hits))

    def checked(self, term: str, means: str) -> tuple[str, str]:
        """The two as they are kept; refused with the reason when they can't be."""
        term, means = " ".join(term.split()), " ".join(means.split())
        if not re.search(r"\w", term) or not re.search(r"\w", means):
            raise MemoryRefused("a meaning needs the word and what it means")
        if len(term) > LONGEST_TERM or len(means) > self.config.max_chars:
            raise MemoryRefused(f"a word has {LONGEST_TERM} characters at most and its meaning {self.config.max_chars}")
        if figure := meaning_figure(term, means, self.memory.is_measure):
            raise MemoryRefused(f"'{figure}' is a figure, and figures are read anew each time",
                                fix="a limit can be kept: say what the number draws the line at, as in 'over 30 days'")
        self.memory.allows(f"{term}: {means}")
        return term, means

    async def save(self, shelf: Shelf, term: str, means: str, *, thread: str | None = None) -> Item:
        term, means = self.checked(term, means)
        key, have = key_of(term), await shelf.all()
        if key not in have and len(have) >= self.config.most:
            raise MemoryRefused(f"{self.config.most} meanings are kept already", fix="delete one first")
        old = have.get(key)
        value: Value = {"term": term, "means": means, "at": old["at"] if old else now(), "changed_at": now(),
                        "from": thread, "replaced": self.replaced(key, old) if old and old["means"] != means else None}
        await shelf.put(key, value)
        return self._item(key, value)

    def _item(self, key: str, value: Value) -> Item:
        return Item(id=key, kind=self.name, title=value["term"], text=value["means"], at=value["at"],
                    changed_at=value["changed_at"], chat=public_thread(value["from"]) if value.get("from") else None,
                    before=self.before(value, "means"), editable=["title", "text"])

    async def items(self, shelf: Shelf) -> list[Item]:
        return [self._item(key, value) for key, value in (await shelf.all()).items()]

    async def add(self, shelf: Shelf, values: Mapping[str, Any]) -> Item:
        return await self.save(shelf, str(values.get("title") or ""), str(values.get("text") or ""))

    async def change(self, shelf: Shelf, id: str, values: Mapping[str, Any]) -> Item:
        old = await self.one(shelf, id)
        made = await self.save(shelf, str(values.get("title") or old["term"]), str(values.get("text") or old["means"]),
                               thread=old.get("from"))
        if made.id != id:
            await shelf.drop(id)
        return made

    async def forget_chat(self, shelf: Shelf, thread: str) -> None:
        """A meaning outlives the chat it was said in; only the way back to it goes."""
        for key, value in (await shelf.all(**{"from": thread})).items():
            await shelf.put(key, value | {"from": None})

    def tools(self, *, can_ask: bool) -> Sequence[BaseTool]:
        asks = self.memory.config.confirm != "never"
        if asks and not can_ask:
            return []

        async def remember_meaning(word: str, means: str, runtime: Runtime) -> tuple[str, dict[str, Any]]:
            ctx = current(runtime)
            try:
                word, means = self.checked(word, means)
            except MemoryRefused as exc:
                return refused(f"Not kept: {exc.advice}")

            async def save() -> Item:
                shelf = self.memory.of(ctx).shelf(ctx.principal, self.name)
                item = await self.save(shelf, word, means, thread=ctx.thread_id)
                add_own_words(ctx, f"{word}: {means}")
                return item

            return await offer(
                self.memory, ctx, ctx.display.say(ASKS, word=word, means=means), ask=asks, save=save,
                kept="Kept as their own meaning. Read their words by it from now on, and say in a few words that you "
                     "kept it.", otherwise="Read their words that way for this question only.")

        return [StructuredTool.from_function(
            coroutine=remember_meaning, name=NAME, response_format="content_and_artifact", description=(
            "Remember what a word means to the person, when they say so ('by regulars I mean those who came in the "
            "last month', 'my branch is the one in the harbour') or ask you to remember such a thing. Give the word "
            "and its meaning in their own words, before you work on the rest of their question. "
            + ("They are asked first. " if asks else "")
            + "Never for a figure or a result: those are read anew each time. Nothing is remembered without this "
              "tool, so never say you will remember something you did not keep."))]
