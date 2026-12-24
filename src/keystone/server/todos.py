"""The to-do list over HTTP, for its person: `GET/POST /todos`, `GET/PATCH/DELETE /todos/{id}`, and
`POST /todos/{id}/start`, which has an agent work on an item in a chat of its own."""

from __future__ import annotations

import uuid
from datetime import date
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from keystone.core.principal import Principal, public_thread, thread_key
from keystone.core.todos import Todo, TodoEdit, TodoError
from keystone.server.capabilities import TODOS, requires
from keystone.server.chats import Chats
from keystone.server.config import one_of, served_agents
from keystone.server.errors import refuse_with
from keystone.server.paging import Paged
from keystone.todos import Todos

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(TODOS))]


class New(BaseModel):
    title: str
    note: str = ""
    due: date | None = None
    channel: str | None = None


class Start(BaseModel):
    agent: str | None = None
    """Who works on it; None: the first agent served."""


def shown(todo: Todo) -> dict[str, Any]:
    """The item as its person sees it."""
    chats = {f"{name}_id": public_thread(key) if key else None
             for name, key in (("thread", todo.thread), ("work", todo.work))}
    return todo.model_dump(mode="json", exclude={"owner", "thread", "work", "run_id"}) | chats


def todo_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    """`Todos` made for the Keystone before are used."""
    todos: Todos = keystone.service("todos", Todos)
    refuse_with(app, 422, TodoError)

    async def placed(person: Principal, channel: str | None) -> None:
        if channel is not None:
            await keystone.services["channels"].get(person, channel)

    @app.get("/todos")
    async def listed(person: Person, page: Paged, show: Literal["live", "ended"] = "live") -> dict[str, Any]:
        """What is suggested, open and put off, all at once; or what is done and dropped, in pages."""
        if show == "live":
            return {"todos": [shown(t) for t in await todos.live(person)], "next": None}
        found, more = await page.of(partial(todos.ended, person), lambda t: (t.updated_at, t.id))
        return {"todos": [shown(t) for t in found], "next": more}

    @app.post("/todos")
    async def add(body: New, person: Person) -> dict[str, Any]:
        """A new item, or the live one of that title."""
        await placed(person, body.channel)
        return shown(await todos.add(person, body.title, body.note, due=body.due, channel=body.channel))

    @app.get("/todos/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return shown(await todos.get(person, id))

    @app.patch("/todos/{id}")
    async def edit(id: str, body: TodoEdit, person: Person) -> dict[str, Any]:
        await placed(person, body.channel)
        return shown(await todos.edit(person, id, body))

    @app.delete("/todos/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        await todos.delete(person, id)
        return {"deleted": True}

    @app.post("/todos/{id}/start")
    async def start(id: str, person: Person, body: Start | None = None) -> dict[str, Any]:
        """The chat an agent works on it in: a new one, or the one there is."""
        agent = one_of(served_agents(keystone, app.state.config), body.agent if body else None)
        return shown(await _start(keystone, todos, chats, person, id, agent))


async def _start(keystone: Keystone, todos: Todos, chats: Chats, person: Principal, id: str, agent: str) -> Todo:
    new = uuid.uuid4().hex

    def taken(todo: Todo) -> Todo:
        if not todo.live:
            raise TodoError(f"'{todo.title}' is {todo.state}", fix="open it again first")
        return todo.model_copy(update={"state": "open", "work": todo.work or thread_key(person, new)})

    todo = await todos.change(person, id, taken)
    assert todo.work is not None
    await chats.ask(person, public_thread(todo.work), todo.title, agent, f"{todo.title}\n\n{todo.note}".strip(),
                    by_agent=todo.by_agent)
    if todo.channel is not None:
        await keystone.services["channels"].put(person, todo.work, todo.channel)
    return todo
