"""A person's binders. A chat is in one or in none; each question asked in it reads the binder as it is then."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from keystone.binders.config import BindersConfig
from keystone.core.errors import KeystoneError, existing
from keystone.core.hashing import new_id
from keystone.core.principal import Principal, thread_key
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.state import add_own_words
from keystone.documents import Attachments
from keystone.storage import Binder, BindersHere, BinderStore, LastingBinders
from keystone.storage.shared import StoreInUse
from keystone.tools import SHELVES, FileShelf

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST_NAME = 80
LONGEST_ABOUT = 500
BINDER = "binder"
"""The service with the binder a run's chat is in."""


class BinderError(KeystoneError):
    code = "binder.refused"


class Binders:
    def __init__(self, keystone: Keystone, config: BindersConfig | Mapping[str, Any] | None = None, *,
                 store: BinderStore | None = None) -> None:
        """`config`: the project's `binders:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(BindersConfig, "binders", keystone.project, config)
        self.store: StoreInUse[BinderStore] = StoreInUse(keystone, store, BindersHere, LastingBinders)
        chats = keystone.attachments
        self.files = Attachments(
            chats.config.model_copy(update={"dir": self.config.dir, "max_files": self.config.max_files,
                                            "keep_days": None}),
            keystone.builder.root, chats.see, holder="binder", prefix="doc")
        """What is in them. A file's key is the binder's, made as a chat's is (`key`)."""
        keystone.services["binders"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.on_run.append(self._note)
        self._place = keystone.memory.place_of
        if self.config.memory == "own":
            keystone.memory.place_of = self._remembered_in
        keystone.builder.notes.append(_told)
        keystone.builder.forget()

    def __bool__(self) -> bool:
        return self.keystone.features.binders and self.given

    @staticmethod
    def key(person: Principal, id: str) -> str:
        return thread_key(person, id)

    async def all(self, person: Principal) -> list[Binder]:
        return await (await self.store()).all(person.hashed_id())

    async def add(self, person: Principal, name: str, about: str = "", instructions: str = "") -> Binder:
        """A new binder, or the one of that name, as it is."""
        made = Binder(id=new_id(), owner=person.hashed_id(),
                      **self._checked(name=name, about=about, instructions=instructions))
        kept = await (await self.store()).named(made, most=self.config.most)
        if kept is None:
            raise BinderError(f"there are {self.config.most} binders already", fix="delete one first")
        return kept

    async def get(self, person: Principal, id: str) -> Binder:
        return existing(await (await self.store()).get(person.hashed_id(), id), f"binder '{id}'")

    async def change(self, person: Principal, id: str, **changes: str | None) -> Binder:
        """Its `name`, `about` or `instructions`. The next question in each of its chats reads it so."""
        kept = self._checked(**{k: v for k, v in changes.items() if v is not None}) | {"updated_at": utcnow()}
        return existing(await (await self.store()).change(
            person.hashed_id(), id, lambda b: b.model_copy(update=kept)), f"binder '{id}'")

    async def delete(self, person: Principal, id: str) -> None:
        """With its files and what was remembered for it alone. Its chats stay, in no binder."""
        await self.get(person, id)
        await (await self.store()).delete(person.hashed_id(), id)
        await asyncio.to_thread(self.files.folders.drop, self.key(person, id))
        memory = self.keystone.memory
        if memory and memory.knows(person):
            await memory.within(id).clear(person)

    async def put(self, person: Principal, thread: str, binder: str | None) -> None:
        """A chat (its stored thread) is in this binder from its next question on, or in none. What was remembered of
        it stays where it was kept."""
        if binder is not None:
            await self.get(person, binder)
        await (await self.store()).put(thread, binder)

    async def follow(self, thread: str, opened_from: str) -> None:
        """A chat that an agent opens is in the binder of the one it was opened from."""
        if self and (binder := await (await self.store()).of(opened_from)) is not None:
            await (await self.store()).put(thread, binder.id)

    def _checked(self, **said: str) -> dict[str, str]:
        """The words as they are kept; refused when they are too long or no name."""
        most = {"name": LONGEST_NAME, "about": LONGEST_ABOUT, "instructions": self.config.instructions_chars}
        kept = {k: " ".join(v.split()) if k == "name" else v.strip() for k, v in said.items()}
        for field, text in kept.items():
            if len(text) > most[field]:
                raise BinderError(f"the {field} of a binder may have {most[field]:,} characters")
        if kept.get("name") == "":
            raise BinderError("a binder needs a name")
        return kept

    # what runs find

    async def _in(self, ctx: RunContext) -> Binder | None:
        """The binder the run's chat is in, looked up once a run."""
        if not self or ctx.thread_id is None:
            return None
        if BINDER not in ctx.services:
            ctx.services[BINDER] = await (await self.store()).of(ctx.thread_id)
        found: Binder | None = ctx.services[BINDER]
        return found

    async def _remembered_in(self, ctx: RunContext) -> str:
        binder = await self._in(ctx)
        return binder.id if binder is not None else await self._place(ctx)

    async def _note(self, ctx: RunContext) -> None:
        """The run reads the binder's files, and may use what the person wrote in it as their own words."""
        binder = await self._in(ctx)
        if binder is None:
            return
        add_own_words(ctx, binder.instructions, binder.about)
        ctx.services[SHELVES] = [*(ctx.service(SHELVES) or []), FileShelf(
            self.files, thread_key(ctx.principal, binder.id), f"in the binder “{binder.name}”, for all its chats")]

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).put(thread, None)


def _told(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the question in a binder's chat (a context provider)."""
    binder: Binder | None = ctx.service(BINDER)
    if binder is None or not (binder.about or binder.instructions):
        return None
    said = [f"This chat is in the person's binder “{binder.name}”" + (f": {binder.about}" if binder.about else ".")]
    if binder.instructions:
        said.append("What they wrote there for all its chats, in their own words. Follow it like a wish they say now; "
                    f"what they ask now wins, and it allows nothing that needs their yes:\n{binder.instructions}")
    return "\n".join(said)
