"""What an agent keeps of its own work with a person: what the two agreed, what turned out to be a false alarm, where it
stopped. The agent writes it, reads all of it with each question, also when nobody is there, and no other agent sees
it. In a binder it has one of the binder's own. The person can read, correct and delete every line."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import Field

from keystone.core.clock import today
from keystone.core.hashing import new_id
from keystone.core.holding import refused
from keystone.core.principal import public_thread
from keystone.core.run import RunContext, current
from keystone.core.sources import outside_sources
from keystone.core.tooling import Runtime
from keystone.core.turns import Turns
from keystone.core.words import phrase
from keystone.memory.config import NotebookConfig
from keystone.memory.kind import Item, MemoryKind, MemoryRefused
from keystone.memory.shelf import Shelf, Value, now

NAME = "note_down"
STRUCK, LAST = "struck", "last"
"""What is kept beside the lines: the one that was struck out last, so that its person can have it back."""


def agent_of(ctx: RunContext) -> str:
    """Whose notebook a run reads: the agent's that is at work now."""
    return str(getattr(ctx.service("spec"), "name", "") or ctx.service("entry") or "")


def _holds(line: Value, day: date) -> bool:
    return not line.get("until") or date.fromisoformat(line["until"]) >= day


class Notebook(MemoryKind):
    label = phrase("What your agents note for themselves")
    apart = True
    alone = True

    def __init__(self, config: NotebookConfig | None = None) -> None:
        self.config = config or NotebookConfig()
        self._writing = Turns()

    async def load(self, shelf: Shelf) -> list[Value]:
        """Every agent's; `say_in` picks. A line whose last day is over goes by itself: a day later, for it may still
        be that day where its person is."""
        kept, yesterday = await shelf.all(), datetime.now(UTC).date() - timedelta(days=1)
        for id in [k for k, v in kept.items() if not _holds(v, yesterday)]:
            await shelf.drop(id)
            del kept[id]
        return sorted(({**v, "id": k} for k, v in kept.items()), key=lambda v: (v["n"], v["at"]))

    def say_in(self, ctx: RunContext, loaded: Any, question: str) -> str | None:
        own = [v for v in loaded or () if v["agent"] == agent_of(ctx) and _holds(v, today(ctx))]
        if not own:
            return None
        return (f"Your own notebook about your work for this person, as you kept it with `{NAME}`. Go by it; what they "
                "say now wins:\n" + "\n".join(
                    f"{v['n']}. {v['text']} (noted {v['at'][:10]}{', until ' + v['until'] if v.get('until') else ''})"
                    for v in own))

    async def items(self, shelf: Shelf) -> list[Item]:
        return [self._item(v["id"], v) for v in await self.load(shelf)]

    def _item(self, id: str, value: Value) -> Item:
        return Item(id=id, kind=self.name, title=value["text"], at=value["at"], changed_at=value["changed_at"],
                    source=value["source"], agent=value["agent"], until=value.get("until"), before=self.before(value),
                    chat=public_thread(value["from"]) if value.get("from") else None, editable=["title"])

    async def change(self, shelf: Shelf, id: str, values: Mapping[str, Any]) -> Item:
        """The person puts a line right; from then on it is theirs, and the agent leaves it alone."""
        async with self._writing.of(shelf.namespace):
            old = await self.one(shelf, id)
            text = self.line(str(values.get("title") or old["text"]), self.config.max_chars)
            value = old | {"text": text, "source": "person", "changed_at": now(), "replaced": self.replaced(id, old)}
            await shelf.put(id, value)
            return self._item(id, value)

    async def take_back(self, shelf: Shelf, id: str) -> Item | None:
        struck = await shelf.beside(STRUCK).get(LAST)
        if struck is not None and struck["id"] == id and await shelf.get(id) is None:
            await shelf.put(id, struck["value"])
            await shelf.beside(STRUCK).clear()
            return self._item(id, struck["value"])
        return await super().take_back(shelf, id)

    async def clear(self, shelf: Shelf) -> None:
        await shelf.beside(STRUCK).clear()
        await shelf.clear()

    async def forget_chat(self, shelf: Shelf, thread: str) -> None:
        """What was agreed holds on when the chat it was agreed in is gone; only the way back to it goes."""
        for id, value in (await shelf.all(**{"from": thread})).items():
            await shelf.put(id, value | {"from": None})

    async def note(self, shelf: Shelf, ctx: RunContext, text: str, line: int | None, until: date | None) -> Item:
        """Write a line, write it anew, or, without words, strike it out."""
        agent, day = agent_of(ctx), today(ctx)
        if until is not None and until < day:
            raise MemoryRefused(f"{until} is over", fix="give a day to come, or none")
        async with self._writing.of(shelf.namespace):
            own = {v["n"]: v for v in await self.load(shelf) if v["agent"] == agent and _holds(v, day)}
            if line is not None and line not in own:
                raise MemoryRefused(f"there is no line {line}", fix=f"there are: {', '.join(map(str, own)) or 'none'}")
            old = own[line] if line is not None else None
            if old is not None and old["source"] == "person":
                raise MemoryRefused(f"the person wrote line {line} themselves, and only they change it")
            if not text.strip():
                return await self._strike(shelf, old)
            if old is None and len(own) >= self.config.most:
                raise MemoryRefused(f"it has {self.config.most} lines already",
                                    fix="strike one out that no longer matters, or make one of two")
            value: Value = {"text": self.line(text, self.config.max_chars), "agent": agent, "source": "agent",
                            "n": old["n"] if old else max(own, default=0) + 1, "at": old["at"] if old else now(),
                            "changed_at": now(), "until": until.isoformat() if until else None, "from": ctx.thread_id,
                            "replaced": self.replaced(old["id"], old) if old else None}
            id = old["id"] if old else new_id()
            await shelf.put(id, value)
            return self._item(id, value)

    async def _strike(self, shelf: Shelf, old: Value | None) -> Item:
        if old is None:
            raise MemoryRefused("there is nothing to note", fix="say in `line` which one to strike out")
        await shelf.beside(STRUCK).put(LAST, {"id": old["id"], "value": old})
        await shelf.drop(old["id"])
        return self._item(old["id"], old).model_copy(update={"title": "", "before": old["text"]})

    def tools(self, *, can_ask: bool) -> Sequence[BaseTool]:
        async def note_down(
                runtime: Runtime,
                text: Annotated[str, Field(description=(
                    "one short sentence that still makes sense in months; empty to strike a line out"))] = "",
                line: Annotated[int | None, Field(description="the number of the line it takes the place of")] = None,
                until: Annotated[date | None, Field(description=(
                    "the last day it holds, as 2026-03-01, where it has one"))] = None) -> tuple[str, dict[str, Any]]:
            ctx = current(runtime)
            if ctx.frame.depth > 0:
                return refused("Not noted: only the agent that leads the work writes in the notebook.")
            if not await self.memory.may_learn(ctx):
                return refused("Not noted: nothing of this chat is kept. It holds for this chat only.")
            if ctx.alone and (read := outside_sources(ctx)):
                return refused(f"Not noted: this run has read what others wrote ({read[0]}), and nobody is there to "
                               "see what is noted.")
            try:
                item = await self.note(self.memory.of(ctx).shelf(ctx.principal, self.name), ctx, text, line, until)
            except MemoryRefused as exc:
                return refused(f"Not noted: {exc.advice}")
            ctx.emit("memory.saved", kind=self.name, key=item.id, text=item.title, before=item.before,
                     source=item.source)
            return "Noted: you read it with every question from now on." if item.title else "Struck out.", {}

        return [StructuredTool.from_function(
            coroutine=note_down, name=NAME, response_format="content_and_artifact", description=(
                "Write in your own notebook, which you read before every question and every job, in all chats with the "
                "person: what you two agreed about the work ('we leave out the days before a holiday'), what turned "
                "out to be a false alarm, what to do otherwise next time. Use it when they settle how something is to "
                "be done from now on. Not how they like answers or who they are, never a figure or a result, and "
                "nothing that only matters now. With `line` it takes the place of that line; with `line` and no text "
                "the line is struck out. Without this tool nothing is noted, so never say that you did."))]
