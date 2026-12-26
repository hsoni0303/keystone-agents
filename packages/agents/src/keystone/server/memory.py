"""What is remembered of the caller, over HTTP: theirs to read, to correct, to add to, to delete, and to switch off.
Nobody's memory but one's own can be asked for: no route takes a person's name."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Request
from pydantic import BaseModel, Field

from keystone.core.principal import Principal
from keystone.memory import Change, Choices, Item, Memory, MemoryRefused
from keystone.server.capabilities import BINDERS, MEMORY, require, requires
from keystone.server.config import ServerConfig
from keystone.server.errors import checked_text, refuse_with
from keystone.server.paging import Page, Paged
from keystone.storage.shared import Place, paged

if TYPE_CHECKING:
    from keystone.agents import Keystone

Owner = Annotated[Principal, Depends(requires(MEMORY))]
LONGEST = 4_000


async def _kept(request: Request, person: Owner, binder: str | None = None) -> Memory:
    keystone: Keystone = request.app.state.keystone
    if binder is None:
        return keystone.memory
    require(request.app, BINDERS, person)
    return keystone.memory.within((await keystone.services["binders"].get(person, binder)).id)


Kept = Annotated[Memory, Depends(_kept)]


class Switches(BaseModel):
    learn: bool | None = None
    use: bool | None = None


class Line(BaseModel):
    title: str | None = Field(default=None, max_length=LONGEST)
    text: str | None = Field(default=None, max_length=LONGEST)

    def given(self) -> dict[str, str]:
        return self.model_dump(exclude_none=True)


class Said(BaseModel):
    words: str


def _at(item: Item) -> Place:
    return datetime.fromisoformat(item.changed_at or item.at), item.id


async def _shown(items: list[Item], page: Page) -> dict[str, Any]:
    async def read(*, limit: int, after: Place | None) -> list[Item]:
        return paged(items, _at, limit, after)

    found, more = await page.of(read, _at)
    return {"items": [i.model_dump() for i in found], "next": more}


def memory_routes(app: FastAPI, keystone: Keystone, config: ServerConfig) -> None:
    memory = keystone.memory
    refuse_with(app, 422, MemoryRefused)

    @app.get("/memory")
    async def about(person: Owner) -> dict[str, Any]:
        """The person's switches, and the kinds of memory there are."""
        return (await memory.choices(person)).model_dump() | {
            "kinds": [{"id": name, "label": keystone.display.say(kind.label), "adds": kind.adds, "told": kind.told,
                       "tidies": kind.tidies,
                       "parts": [{"id": p, "label": keystone.display.say(said)} for p, said in kind.parts.items()]}
                      for name, kind in memory.kinds.items()]}

    @app.patch("/memory")
    async def switch(body: Switches, person: Owner) -> Choices:
        return await memory.choose(person, learn=body.learn, use=body.use)

    _kind_routes(app, config)


def _kind_routes(app: FastAPI, config: ServerConfig) -> None:
    """What is kept: of all chats, or with `?binder=` for that binder alone."""

    @app.delete("/memory")
    async def forget_all(person: Owner, memory: Kept) -> dict[str, bool]:
        """Without `?binder=` also what is kept for each of them."""
        await memory.clear(person)
        return {"cleared": True}

    @app.get("/memory/{kind}")
    async def items(kind: str, person: Owner, memory: Kept, page: Paged) -> dict[str, Any]:
        return await _shown(await memory.items(person, kind), page)

    @app.post("/memory/{kind}")
    async def add(kind: str, person: Owner, memory: Kept, body: Line | None = None) -> Item:
        return await memory.remember(person, kind, **(body or Line()).given())

    @app.delete("/memory/{kind}")
    async def forget_kind(kind: str, person: Owner, memory: Kept) -> dict[str, bool]:
        await memory.clear(person, kind)
        return {"cleared": True}

    @app.patch("/memory/{kind}/{id}")
    async def change(kind: str, id: str, body: Line, person: Owner, memory: Kept) -> Item:
        return await memory.change(person, kind, id, **body.given())

    @app.delete("/memory/{kind}/{id}")
    async def forget(kind: str, id: str, person: Owner, memory: Kept) -> dict[str, bool]:
        await memory.drop(person, kind, id)
        return {"deleted": True}

    @app.post("/memory/{kind}/{id}/undo")
    async def take_back(kind: str, id: str, person: Owner, memory: Kept) -> dict[str, Item | None]:
        """Undo what was just kept (`memory.saved`): the words it took the place of are back, or it is gone."""
        return {"item": await memory.take_back(person, kind, id)}

    @app.post("/memory/{kind}/changes")
    async def propose(kind: str, body: Said, person: Owner, memory: Kept) -> Change:
        """What the person's own words would change; nothing does until it is applied."""
        return await memory.propose(person, kind, checked_text(body.words, config.max_question_chars))

    @app.post("/memory/{kind}/tidy")
    async def tidy(kind: str, person: Owner, memory: Kept) -> Change:
        """What would make it shorter: lines that say the same become one, and those that no longer hold go, each with
        why. Applied and undone like any other change."""
        return await memory.tidy(person, kind)

    @app.post("/memory/{kind}/changes/{id}/apply")
    async def apply(kind: str, id: str, person: Owner, memory: Kept) -> Change:
        return await memory.apply(person, kind, id)

    @app.post("/memory/{kind}/changes/{id}/undo")
    async def undo(kind: str, id: str, person: Owner, memory: Kept) -> Change:
        return await memory.undo(person, kind, id)
