"""The to-do lists of a Keystone. What people do takes the person who acts, from your sign-in; what agents do is in
`keystone.todos.tools`."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from keystone.core.check import named_by
from keystone.core.errors import NotFoundError, existing
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.run import RunContext
from keystone.core.todos import Todo, TodoEdit, TodoError, edited, noted, titled
from keystone.storage import LastingTodos, TodosHere, TodoStore
from keystone.storage.shared import PAGE, Place, StoreInUse
from keystone.todos.config import TodosConfig
from keystone.todos.tools import ON_LIST, todo_tools
from keystone.tools import REPORT_TODO, TODO_TOOLS

if TYPE_CHECKING:
    from keystone.agents import Keystone


ON_LIST_NOTE = ("This chat works on an item of the person's to-do list. When you are done, or can't go on, say so "
                f"there with `{REPORT_TODO}` before you answer.")


class Todos:
    def __init__(self, keystone: Keystone, config: TodosConfig | Mapping[str, Any] | None = None, *,
                 store: TodoStore | None = None) -> None:
        """`config`: the project's `todos:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(TodosConfig, "todos", keystone.project, config)
        self.on_edit: list[Callable[[str], Awaitable[object]]] = []
        """Each called with the id of an item its person changed or deleted."""
        self.store: StoreInUse[TodoStore] = StoreInUse(keystone, store, TodosHere, LastingTodos)
        keystone.services["todos"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.on_run.append(self._note)
        for tool in todo_tools(self):
            keystone.builder.defined_tools.setdefault(tool.name, tool)
        keystone.builder.notes.append(self._on_list)
        keystone.builder.forget()

    def __bool__(self) -> bool:
        """Whether the project uses the list: it has the section, or an agent has one of the tools."""
        return self.keystone.features.todos and (
            self.given or named_by(TODO_TOOLS, self.keystone.agents))

    async def live(self, person: Principal) -> list[Todo]:
        return await (await self.store()).live(person.hashed_id())

    async def ended(self, person: Principal, *, limit: int = PAGE, after: Place | None = None) -> list[Todo]:
        return await (await self.store()).ended(person.hashed_id(), limit=limit, after=after)

    async def get(self, person: Principal, id: str) -> Todo:
        return existing(await (await self.store()).get(person.hashed_id(), id), _item(id))

    async def add(self, person: Principal, title: str, note: str = "", *, due: date | None = None,
                  channel: str | None = None, **by: Any) -> Todo:
        """A new item, or the live one of that title. `by`: what an agent's item says of where it comes from."""
        todo = Todo(id=uuid.uuid4().hex[:8], owner=person.hashed_id(), title=titled(title), note=noted(note), due=due,
                    channel=channel, **by)
        added = await (await self.store()).add(todo, most=self.config.most)
        if added is None:
            raise TodoError(f"the list has {self.config.most} items already", fix="complete or drop some first")
        return added

    async def edit(self, person: Principal, id: str, asked: TodoEdit | Mapping[str, Any]) -> Todo:
        """Accept, put off, complete, drop, take up again, or write anew."""
        edit = asked if isinstance(asked, TodoEdit) else TodoEdit.model_validate(dict(asked))
        changed = await self.change(person, id, lambda todo: edited(todo, edit))
        await self._tell(id)
        return changed

    async def _tell(self, id: str) -> None:
        for tell in self.on_edit:
            await tell(id)

    async def change(self, person: Principal, id: str, rule: Callable[[Todo], Todo]) -> Todo:
        return existing(await (await self.store()).change(person.hashed_id(), id, rule), _item(id))

    async def delete(self, person: Principal, id: str) -> None:
        if not await (await self.store()).delete(person.hashed_id(), id):
            raise NotFoundError(f"no {_item(id)}")
        await self._tell(id)

    async def _note(self, ctx: RunContext) -> None:
        """A run in the chat that works on an item knows which it is."""
        if self and ctx.thread_id is not None:
            found = await (await self.store()).worked_in(ctx.thread_id)
            if found is not None and found.owner == ctx.principal.hashed_id():
                ctx.services[ON_LIST] = found.id

    def _on_list(self, ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        """What stands after the question where an agent works on an item (a context provider)."""
        if ctx.service(ON_LIST) is None or ctx.frame.depth > 0 or not self or (
                REPORT_TODO not in self.keystone.agent(str(ctx.service("entry"))).tool_names()):
            return None
        return ON_LIST_NOTE

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).leave_chat(thread)


def _item(id: str) -> str:
    return f"item '{id}' on the list"
