"""`add_todo`, `todos`, `report_todo` and `change_todo`: what an agent does with the person's to-do list. It accepts,
completes or drops an item only on the person's yes to that very change. What it writes is read later and elsewhere, so
figures are filled in as they are now."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import Field

from keystone.context.own import own_words
from keystone.core.clock import today
from keystone.core.display import figure
from keystone.core.errors import KeystoneError
from keystone.core.pack import calendar_of
from keystone.core.question import NO_SAID, YES_SAID, agreed, without_yes
from keystone.core.references import BRACED
from keystone.core.render import render
from keystone.core.run import UNATTENDED, RunContext, current
from keystone.core.todos import TodoEdit, TodoError, reported
from keystone.core.tooling import Runtime, messages_of, own_tool, with_meta
from keystone.core.words import phrase
from keystone.tools import CHANGE_TODO, TODOS
from keystone.tools.period import day_of
from keystone.verify.given import stated

if TYPE_CHECKING:
    from keystone.todos.book import Todos

ON_LIST = "on_list"
"""The service that names the item this chat works on."""
Decided = Literal["open", "later", "done", "dropped"]
ASKED: Final[dict[Decided, tuple[str, str]]] = {
    "open": (phrase("Put “{}” on your list?"), YES_SAID), "later": (phrase("Put “{}” off for later?"), YES_SAID),
    "done": (phrase("Is “{}” done?"), phrase("Yes, it is done")),
    "dropped": (phrase("Drop “{}” from your list?"), phrase("Yes, drop it"))}
"""What the person is asked before an item changes, and the answer that agrees."""


def _text(ctx: RunContext, runtime: Runtime, text: str) -> str:
    """The text as it is kept: what it states has a source, and its references are filled in."""
    stated(ctx, messages_of(runtime), BRACED.sub(" ", text))
    shown = render(text, ctx.results, ctx.display)
    if shown.unresolved:
        raise TodoError(f"{{{shown.unresolved[0]}}} names no figure that is held")
    return shown.text


def _due(ctx: RunContext, said: str | None) -> date | None:
    return day_of(said, today(ctx), calendar_of(ctx.pack)) if said else None


def _kept(ctx: RunContext) -> str | None:
    """Why nothing can be written down here."""
    if ctx.frame.depth > 0:
        return "only the agent the person talks to writes on their list"
    return "nothing is kept from an incognito chat" if ctx.incognito else None


def todo_tools(todos: Todos) -> list[BaseTool]:
    return [make(todos) for make in (_add, _list, _report, _change)]


def _add(todos: Todos) -> BaseTool:
    async def add_todo(
            title: Annotated[str, Field(description=(
                "what is to be done, as short as on a list, in the person's own words where they gave them"))],
            runtime: Runtime,
            note: Annotated[str, Field(description="only what is needed to do it later; figures by reference")] = "",
            due: Annotated[str | None, Field(description=(
                "the day as the person said it: friday, tomorrow, in 3 days, 1 March; leave out when they named none"
            ))] = None,
    ) -> str:
        ctx = current(runtime)
        try:
            if why := _kept(ctx):
                raise TodoError(why, fix="say it in the answer")
            store, whose = await todos.store(), ctx.principal.hashed_id()
            title, note, day = _text(ctx, runtime, title), _text(ctx, runtime, note), _due(ctx, due)
            asked = todos.config.own_words and ctx.service(UNATTENDED) is None and own_words(ctx, title)
            if not asked and (before := await store.dropped(whose, title)) is not None:
                raise TodoError(f"the person dropped “{before.title}” before", fix="don't suggest it again")
            if await store.suggested_by(ctx.run_id) >= todos.config.per_question:
                raise TodoError("this question has put as many items on the list as it may", fix="name the rest")
            added = await todos.add(ctx.principal, title, note, due=day, state="open" if asked else "suggested",
                                    by_agent=True, thread=ctx.thread_id, run_id=ctx.run_id)
        except KeystoneError as exc:
            return f"Not written down: {exc.advice}"
        if added.run_id != ctx.run_id:
            return f"“{added.title}” is on the list already ({added.state})."
        ctx.emit("todo.added", id=added.id, title=added.title, state=added.state)
        when = f", due {figure(added.due.isoformat(), "date", ctx.display)}" if added.due else ""
        return (f"“{added.title}” is on the person's list{when}." if asked else
                f"“{added.title}” is suggested{when}: it is on the list once the person accepts it. Say so in a few "
                "words.")

    return own_tool(add_todo, description=(
        "Write something down on the person's to-do list: when they ask for it, or when your answer leaves "
        "something that they have to do themselves. Not for what you can do now, and never more than it takes."),
        lasting=True)


def _list(todos: Todos) -> BaseTool:
    async def listed(runtime: Runtime) -> dict[str, Any]:
        """The person's to-do list: what is suggested, open and put off, with days due and what was reported."""
        ctx = current(runtime)
        found = await todos.live(ctx.principal)
        return {"count": len(found), "rows": [
            {"id": t.id, "title": t.title, "state": t.state, "due": t.due.isoformat() if t.due else None,
             "note": t.note or None, "reported": t.report} for t in found]}

    return with_meta(StructuredTool.from_function(coroutine=listed, name=TODOS, description=listed.__doc__),
                     kind="rows", whole=True, returns="report", units={"count": "count", "rows.due": "date"},
                     meanings={"count": "items on the to-do list"})


def _report(todos: Todos) -> BaseTool:
    async def report_todo(
            report: Annotated[str, Field(description=(
                "in one or two sentences, what came of the work and what is left for the person; figures by "
                "reference"))],
            runtime: Runtime,
            id: Annotated[str | None, Field(description=(
                "the item's id from `todos`; leave it out in the chat that works on it"))] = None,
    ) -> str:
        ctx = current(runtime)
        try:
            if why := _kept(ctx):
                raise TodoError(why, fix="say it in the answer")
            which = id or ctx.service(ON_LIST)
            if which is None:
                raise TodoError("this chat works on no item of the list", fix="give the item's id from `todos`")
            text = _text(ctx, runtime, report)
            todo = await todos.change(ctx.principal, str(which), lambda t: reported(t, text))
        except KeystoneError as exc:
            return f"Not reported: {exc.advice}"
        ctx.emit("todo.reported", id=todo.id, title=todo.title)
        return f"The person sees it at “{todo.title}”, which stays {todo.state}: whether it is done is theirs to say."

    return own_tool(report_todo, description=(
        "Say on the person's to-do list how your own work on an item went. It stays open: when the person says that "
        f"something is done or off, use `{CHANGE_TODO}`."), lasting=True)


def _change(todos: Todos) -> BaseTool:
    async def change_todo(
            id: Annotated[str, Field(description="the item's id from `todos`")],
            state: Annotated[Decided, Field(description=(
                "done; dropped: not to be done; later: put off; open: taken on, or taken up again"))],
            runtime: Runtime,
    ) -> str:
        ctx = current(runtime)
        try:
            if ctx.frame.depth > 0:
                raise TodoError("only the agent the person talks to changes their list")
            todo = await todos.get(ctx.principal, id)
            if todo.state == state:
                return f"“{todo.title}” is {state} already."
            question, yes = ASKED[state]
            agrees, said = agreed(ctx, ctx.display.say(question, todo.title), yes, NO_SAID, themselves=True)
            if not agrees:
                return f"“{todo.title}” stays {todo.state}. {without_yes(said, NO_SAID)}"
            await todos.edit(ctx.principal, id, TodoEdit(state=state))
        except KeystoneError as exc:
            return f"Not changed: {exc.advice}"
        ctx.emit("todo.changed", id=todo.id, title=todo.title, state=state)
        return f"“{todo.title}” is {state} now."

    return own_tool(change_todo, description=(
        "Change an item on the person's to-do list when they say that it is done, off, for later or taken on. They "
        "are asked to confirm it."), needs_person=True)
