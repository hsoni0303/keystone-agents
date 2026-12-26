"""What is remembered of a person, across their chats: the kinds of memory a project keeps, the person's switches over
them, and the work around a question: read before it, kept after it."""

from __future__ import annotations

import asyncio
import copy
import logging
import re
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from langchain_core.tools import BaseTool
from langgraph.store.base import BaseStore
from pydantic import BaseModel

from keystone.core.background import Background
from keystone.core.errors import ConfigError, NotFoundError
from keystone.core.pack import Term
from keystone.core.plugins import build_impl
from keystone.core.principal import ANONYMOUS, Principal, owner_of
from keystone.core.run import RunContext
from keystone.core.state import MEANINGS, add_own_words
from keystone.core.tooling import with_meta
from keystone.core.turns import Turns
from keystone.memory.config import MemoryConfig
from keystone.memory.kind import Answered, Change, Item, MemoryKind, MemoryRefused
from keystone.memory.meanings import Meanings
from keystone.memory.notebook import Notebook
from keystone.memory.past_chats import PastChats
from keystone.memory.profile import Profile
from keystone.memory.shelf import Shelf, owners, places
from keystone.models import ModelProvider

log = logging.getLogger("keystone.memory")
REMEMBERED = "remembered"
"""The service with what a run knows of its person."""
KEPT = "remembers"
"""The service that says whether anything of this chat is remembered; none for somebody who has no memory."""
PLACE = "remembered_in"
"""The service with the place (a binder) that what this chat leaves is kept for alone; none: for all chats."""
HERE_ALONE = "The rest counts for this chat and those kept together with it. It goes before what counts everywhere:"
NOT_KEPT = ("Nothing of this chat is remembered afterwards: the person has it so. Don't offer to remember anything, "
            "and if they ask you to, say that it can't be kept in this chat.")
SETTINGS = "settings"
"""The kind of shelf that holds the person's switches and how far each chat was read."""
CHOICES = "choices"
CLOSE_SECONDS = 60.0
"""What is still being kept when the process ends is waited for so long."""

AnsweredIn = Callable[[str], Awaitable[Sequence[Mapping[str, Any]]]]
"""A chat's answered questions as its state keeps them (`keystone.context.recall.Turn`)."""


class Choices(BaseModel):
    """The person's own switches."""

    learn: bool = True
    """Off: nothing new is remembered. What there is stays."""
    use: bool = True
    """Off: nothing that is remembered is read."""


@dataclass
class Remembered:
    loaded: dict[str, Any] = field(default_factory=dict)
    """What each kind read when the question came."""
    here: dict[str, Any] = field(default_factory=dict)
    """The same from what is kept for the chat's place alone."""


def _never(_: str) -> bool:
    return False


async def _anywhere(_: RunContext) -> str:
    return ""


def _first(terms: Sequence[Term]) -> list[Term]:
    """Of a word that has two meanings the first: what counts in one place goes before what counts everywhere."""
    found: dict[str, Term] = {}
    for one in terms:
        found.setdefault(one.term.casefold(), one)
    return list(found.values())


def _incognito(thread: str | None) -> str:
    return f"incognito:{thread}"


class Memory:
    def __init__(self, config: MemoryConfig | None, models: ModelProvider, *, store: Callable[[], BaseStore | None],
                 turns: AnsweredIn, is_measure: Callable[[str], bool] = _never) -> None:
        self.config = config or MemoryConfig()
        self.models, self._store, self._turns, self.is_measure = models, store, turns, is_measure
        self.kinds: dict[str, MemoryKind] = {}
        self.place = ""
        """What this is the memory of: a binder, or all of the person's chats."""
        self.place_of: Callable[[RunContext], Awaitable[str]] = _anywhere
        """Where a chat stands. What it leaves is kept there alone; it is told that and what counts everywhere."""
        self._people = Turns()
        """One at a time writes what is remembered of a person."""
        self._work = Background()
        if config is None:
            return
        ours: dict[str, MemoryKind] = {"meanings": Meanings(config.meanings), "profile": Profile(config.profile),
                                       "past_chats": PastChats(config.past_chats)}
        for name, kind in ours.items():
            if getattr(config, name).enabled:
                self.add(name, kind)
        if config.notebook is not None and config.notebook.enabled:
            self.add("notebook", Notebook(config.notebook))
        for name, impl in config.kinds.items():
            made = build_impl(impl)
            if not isinstance(made, MemoryKind):
                raise ConfigError(f"memory.kinds.{name}: {impl.impl} is no MemoryKind",
                                  fix="make it a subclass of keystone.memory.MemoryKind")
            self.add(name, made)

    def add(self, name: str, kind: MemoryKind) -> None:
        kind.name, kind.label, kind.memory = name, kind.label or name.replace("_", " ").capitalize(), self
        self.kinds[name] = kind

    def __bool__(self) -> bool:
        return bool(self.kinds)

    def kind(self, name: str) -> MemoryKind:
        if name not in self.kinds:
            raise NotFoundError(f"there is no kind of memory '{name}'", fix=f"there are: {', '.join(self.kinds)}")
        return self.kinds[name]

    def allows(self, text: str) -> None:
        """Refused when it holds what the project never remembers. A kind of your own asks this too."""
        for name, pattern in self.config.never.items():
            if re.search(pattern, text, re.IGNORECASE):
                raise MemoryRefused(f"{name} is never remembered here", fix=(
                    "leave it out, and don't put it in other words"))

    @staticmethod
    def knows(person: Principal) -> bool:
        """Whether this is somebody: what strangers say is not remembered, or each would be told about the others."""
        return person.user_id != ANONYMOUS.user_id

    def within(self, place: str) -> Memory:
        """The same memory, of what is kept for that place alone. The person's switches are one for all."""
        found = copy.copy(self)
        found.place = place
        return found

    def of(self, ctx: RunContext) -> Memory:
        """The memory that the run's chat adds to."""
        return self.within(ctx.service(PLACE) or "")

    def shelf(self, person: Principal | str, kind: str) -> Shelf:
        """The person's things of one kind; a person is a principal, or the hash their chats are kept under."""
        store = self._store()
        if store is None:
            raise ConfigError("memory needs a store", fix="add `storage:`, or pass store= to Keystone")
        if isinstance(person, Principal) and not self.knows(person):
            raise NotFoundError("nothing is remembered of somebody who has not said who they are")
        return Shelf(store, person if isinstance(person, str) else person.hashed_id(), kind,
                     "" if kind == SETTINGS else self.place)

    async def choices(self, person: Principal | str) -> Choices:
        return Choices.model_validate(await self.shelf(person, SETTINGS).get(CHOICES) or {})

    async def choose(self, person: Principal, *, learn: bool | None = None, use: bool | None = None) -> Choices:
        changed = {k: v for k, v in (("learn", learn), ("use", use)) if v is not None}
        now = (await self.choices(person)).model_copy(update=changed)
        await self.shelf(person, SETTINGS).put(CHOICES, now.model_dump())
        return now

    async def note(self, ctx: RunContext) -> None:
        """A question came, or one goes on: read what is remembered of its person. A chat asked in once as incognito
        stays so."""
        if not self or not self.knows(ctx.principal):
            return
        settings, mark = self.shelf(ctx.principal, SETTINGS), _incognito(ctx.thread_id)
        choices, marked = await asyncio.gather(self.choices(ctx.principal), settings.get(mark))
        if ctx.incognito and marked is None:
            await settings.put(mark, {"thread": ctx.thread_id})
        ctx.incognito = ctx.incognito or marked is not None
        ctx.services[KEPT] = not ctx.incognito and choices.learn
        ctx.services[PLACE] = await self.place_of(ctx)
        if ctx.incognito or not choices.use:
            return
        own = self.of(ctx)
        found = Remembered(await self._loaded(ctx.principal), await own._loaded(ctx.principal) if own.place else {})
        ctx.services[REMEMBERED] = found
        terms = _first([term for loaded in (found.here, found.loaded) for name in loaded
                        for term in self.kinds[name].terms(loaded[name])])
        ctx.services[MEANINGS] = terms
        add_own_words(ctx, *(f"{t.term}: {t.means}" for t in terms))

    async def _loaded(self, person: Principal) -> dict[str, Any]:
        read = await asyncio.gather(*(k.load(self.shelf(person, k.name)) for k in self.kinds.values()))
        return dict(zip(self.kinds, read, strict=True))

    async def incognito(self, person: Principal, thread: str) -> bool:
        """Whether the chat was asked in as incognito once."""
        return bool(self) and self.knows(person) and await self.shelf(person, SETTINGS).get(
            _incognito(thread)) is not None

    def provider(self, names: Sequence[str]) -> Callable[[RunContext, str, dict[str, Any]], str | None]:
        """What stands after the person's question (a context provider)."""

        def provide(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
            found: Remembered | None = ctx.service(REMEMBERED)
            everywhere, here = (found.loaded, found.here) if found else ({}, {})
            said = [self.kinds[n].say_in(ctx, everywhere[n], question) for n in names
                    if n in everywhere and not (here and self.kinds[n].apart)]
            if own := [text for n in names if n in here and (text := self.kinds[n].say_in(ctx, here[n], question))]:
                said += [HERE_ALONE, *own]
            said.append(NOT_KEPT if ctx.services.get(KEPT) is False else None)
            return "\n\n".join(s for s in said if s) or None

        return provide

    def tools(self, names: Sequence[str], *, can_ask: bool) -> list[BaseTool]:
        return [with_meta(t, kind="keystone", needs_person=not self.kind(n).alone, lasting=True,
                          does="remembers")
                for n in names for t in self.kind(n).tools(can_ask=can_ask)]

    async def may_learn(self, ctx: RunContext) -> bool:
        return self.knows(ctx.principal) and not ctx.incognito and (await self.choices(ctx.principal)).learn

    async def may_use(self, ctx: RunContext) -> bool:
        return self.knows(ctx.principal) and not ctx.incognito and (await self.choices(ctx.principal)).use

    def answered(self, ctx: RunContext) -> None:
        """A question got its answer: keep what the kinds want of it, beside whatever comes next."""
        if self and self.knows(ctx.principal) and not ctx.incognito and ctx.thread_id:
            self.later(self._keep(ctx, ctx.thread_id))

    async def _keep(self, ctx: RunContext, thread: str) -> None:
        """Every question of the chat that was not read yet, so one whose process died is read with the next.
        What was asked with nobody there says nothing of the person: it comes back because it is due."""
        owner = ctx.principal.hashed_id()
        settings, mark = self.shelf(owner, SETTINGS), f"read:{thread}"
        async with self._people.of(owner):
            done = int((await settings.get(mark) or {}).get("n", 0))
            new = [t for t in await self._turns(thread) if int(t["n"]) > done]
            if not new:
                return
            if (await self.choices(owner)).learn:
                answered = [Answered(thread, int(t["n"]), str(t["question"]), str(t["text"]),
                                     datetime.fromisoformat(t["at"]), bool(t.get("outside")), bool(t.get("by_agent")))
                            for t in new if t.get("text") and t.get("at") and not t.get("alone")]
                for name, kind in self.kinds.items() if answered else ():
                    try:
                        await kind.keep(self.of(ctx).shelf(owner, name), answered, ctx)
                    except Exception:
                        log.exception("%s could not keep a question", name)
            await settings.put(mark, {"n": int(new[-1]["n"]), "thread": thread})

    def later(self, work: Coroutine[Any, Any, None]) -> None:
        """Do this beside the answer. `close` waits for it."""

        async def guarded() -> None:
            try:
                await work
            except Exception:
                log.exception("something could not be remembered")

        self._work.start(guarded())

    async def settled(self) -> None:
        """Wait until all that was asked of memory is done."""
        await self._work.settled()

    async def close(self) -> None:
        if not await self._work.settled(within=CLOSE_SECONDS):
            log.warning("some of what was said last is not remembered: it took too long")
            await self._work.cancel()

    async def items(self, person: Principal, kind: str | None = None) -> list[Item]:
        """What is remembered of the person, by kind, the newest first."""
        kinds = [self.kind(kind)] if kind else list(self.kinds.values())
        found = await asyncio.gather(*(k.items(self.shelf(person, k.name)) for k in kinds))
        return [item for items in found for item in sorted(items, key=lambda i: i.changed_at or i.at, reverse=True)]

    async def remember(self, person: Principal, kind: str, **values: Any) -> Item:
        return await self.kind(kind).add(self.shelf(person, kind), values)

    async def change(self, person: Principal, kind: str, id: str, **values: Any) -> Item:
        return await self.kind(kind).change(self.shelf(person, kind), id, values)

    async def drop(self, person: Principal, kind: str, id: str) -> None:
        await self.kind(kind).drop(self.shelf(person, kind), id)

    async def take_back(self, person: Principal, kind: str, id: str) -> Item | None:
        """Undo what was just kept: what it took the place of, where it did, else None."""
        return await self.kind(kind).take_back(self.shelf(person, kind), id)

    async def propose(self, person: Principal, kind: str, words: str) -> Change:
        return await self.kind(kind).propose(self.shelf(person, kind), words, person)

    async def tidy(self, person: Principal, kind: str) -> Change:
        return await self.kind(kind).tidy(self.shelf(person, kind), person)

    async def apply(self, person: Principal, kind: str, id: str) -> Change:
        return await self.kind(kind).apply(self.shelf(person, kind), id)

    async def undo(self, person: Principal, kind: str, id: str) -> Change:
        return await self.kind(kind).undo(self.shelf(person, kind), id)

    async def clear(self, person: Principal, kind: str | None = None, *, everywhere: bool = True) -> None:
        """Forget it all, or all of one kind; of one place's memory only what is kept there, and without `everywhere`
        only what belongs to none. Questions asked until now are not read again; the switches stay."""
        store = self.shelf(person, SETTINGS).store
        for place in [self.place] if self.place or not everywhere else await places(store, person.hashed_id()):
            for one in [self.kind(kind)] if kind else self.kinds.values():
                await one.clear(self.within(place).shelf(person, one.name))

    async def forget_chat(self, thread: str) -> None:
        """A chat was deleted: what was kept from it goes too."""
        store = self._store()
        if not self or store is None:
            return
        keyed = owner_of(thread)
        for owner in {keyed} if keyed else await owners(store, thread=thread):
            async with self._people.of(owner):
                for place in await places(store, owner):
                    for kind in self.kinds.values():
                        await kind.forget_chat(self.within(place).shelf(owner, kind.name), thread)
                await self.shelf(owner, SETTINGS).clear(thread=thread)
