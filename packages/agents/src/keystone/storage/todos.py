"""Where to-do lists are kept, in this process or in Postgres. A change is a rule (`keystone.core.todos`) applied to the
item as it stands."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from keystone.core.todos import LIVE, Todo
from keystone.storage.owned import LastingOwned, OwnedHere
from keystone.storage.shared import PAGE, Place, one_at_a_time, paged

Rule = Callable[[Todo], Todo]


class TodoStore(Protocol):
    async def add(self, todo: Todo, *, most: int) -> Todo | None:
        """Keep a new one. The person's live one of that title, if there is one; None when they have `most` already."""
        ...

    async def get(self, owner: str, id: str) -> Todo | None: ...

    async def change(self, owner: str, id: str, rule: Rule) -> Todo | None:
        """Apply a rule; what the rule raises leaves it as it was."""
        ...

    async def delete(self, owner: str, id: str) -> Todo | None: ...

    async def live(self, owner: str) -> list[Todo]:
        """Suggested, open and put off: the first due first, then the oldest."""
        ...

    async def ended(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[Todo]:
        """Done and dropped, the last changed first."""
        ...

    async def dropped(self, owner: str, title: str) -> Todo | None:
        """The last one of that title that the person dropped."""
        ...

    async def worked_in(self, thread: str) -> Todo | None:
        """The one an agent works on in that chat."""
        ...

    async def suggested_by(self, run_id: str) -> int:
        """How many a run has written down."""
        ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted: a suggestion made there goes with it; what the person took on stays."""
        ...


def _key(title: str) -> str:
    return title.casefold()


def _order(todo: Todo) -> tuple[bool, str, datetime, str]:
    return todo.due is None, str(todo.due or ""), todo.created_at, todo.id


def _left(todo: Todo, thread: str) -> Todo:
    return todo.model_copy(update={name: None for name in ("thread", "work") if getattr(todo, name) == thread})


class TodosHere(OwnedHere[Todo]):
    """To-do lists kept in this process."""

    async def add(self, todo: Todo, *, most: int) -> Todo | None:
        there = await self.live(todo.owner)
        if found := next((t for t in there if _key(t.title) == _key(todo.title)), None):
            return found
        if len(there) >= most:
            return None
        self._kept[todo.id] = todo
        return todo

    async def live(self, owner: str) -> list[Todo]:
        return sorted((t for t in self._of(owner) if t.live), key=_order)

    async def ended(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[Todo]:
        return paged((t for t in self._of(owner) if not t.live), lambda t: (t.updated_at, t.id), limit, after)

    async def dropped(self, owner: str, title: str) -> Todo | None:
        found = [t for t in self._of(owner) if t.state == "dropped" and _key(t.title) == _key(title)]
        return max(found, key=lambda t: t.updated_at, default=None)

    async def worked_in(self, thread: str) -> Todo | None:
        return next((t for t in self._kept.values() if t.work == thread), None)

    async def suggested_by(self, run_id: str) -> int:
        return sum(t.run_id == run_id for t in self._kept.values())

    async def leave_chat(self, thread: str) -> None:
        self._kept = {id: _left(t, thread) for id, t in self._kept.items()
                      if not (t.thread == thread and t.state == "suggested")}


class LastingTodos(LastingOwned[Todo]):
    record, table = Todo, "keystone_todo"
    columns = ("state", "due", "thread", "work", "run_id", "created_at", "updated_at")

    def _row(self, todo: Todo) -> dict[str, Any]:
        return super()._row(todo) | {"title": _key(todo.title)}

    async def add(self, todo: Todo, *, most: int) -> Todo | None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_todo", todo.owner)
            there = await (await conn.execute(
                "SELECT title = %s AS same, body FROM keystone_todo WHERE owner = %s AND state = ANY(%s)",
                (_key(todo.title), todo.owner, list(LIVE)))).fetchall()
            if found := next((row for row in there if row["same"]), None):
                return Todo.model_validate(found["body"])
            if len(there) >= most:
                return None
            await self._add(conn, todo)
        return todo

    async def live(self, owner: str) -> list[Todo]:
        return sorted(await self._all("owner = %s AND state = ANY(%s)", (owner, list(LIVE))), key=_order)

    async def ended(self, owner: str, *, limit: int = PAGE, after: Place | None = None) -> list[Todo]:
        return await self._page("owner = %s AND state IN ('done', 'dropped')", (owner,), "updated_at", limit, after)

    async def dropped(self, owner: str, title: str) -> Todo | None:
        return await self._one("owner = %s AND state = 'dropped' AND title = %s ORDER BY updated_at DESC LIMIT 1",
                               (owner, _key(title)))

    async def worked_in(self, thread: str) -> Todo | None:
        return await self._one("work = %s", (thread,))

    async def suggested_by(self, run_id: str) -> int:
        return await self.storage.count("keystone_todo WHERE run_id = %s", (run_id,))

    async def leave_chat(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_todo WHERE thread = %s AND state = 'suggested'", (thread,))
        for todo in await self._all("thread = %s OR work = %s", (thread, thread)):
            await self.change(todo.owner, todo.id, lambda t: _left(t, thread))
