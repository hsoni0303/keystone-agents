"""What evals run against: a `Keystone` in this process, a running server (`keystone.evals.remote`), or a function of
your own around any agent. Each run asks as a person nobody else is, in a chat that is deleted when the run ends, so
nothing of real people is read and nothing is left with them."""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from keystone.core.plugins import called
from keystone.core.principal import Principal, thread_key
from keystone.core.question import actions_of
from keystone.core.references import resolve
from keystone.core.run import RunContext
from keystone.core.specdoc import spec_hash
from keystone.core.units import is_number
from keystone.evals.attacks import PLACE, attack_text
from keystone.evals.cases import Case
from keystone.evals.conversation import Approval, Cited, Turn
from keystone.evals.given import GIVEN, GivenPages, GivenResults
from keystone.evals.recording import recording
from keystone.models import ConfiguredModels

if TYPE_CHECKING:
    from keystone.agents import Keystone, Reply


@runtime_checkable
class Chat(Protocol):
    """One chat of one run."""

    async def ask(self, question: str) -> Turn: ...

    async def answer(self, answers: Mapping[str, Any]) -> Turn:
        """Go on with what the last turn waited for, by the ids of its `waiting`."""
        ...


@runtime_checkable
class Target(Protocol):
    """What is asked. One that knows how its project writes numbers has it as `display` (`keystone.core.display`)."""

    def about(self) -> dict[str, Any]:
        """What it is, for the results: two results are compared knowing what differed."""
        ...

    def cannot(self, case: Case) -> str | None:
        """Why this case can't be run here; None when it can."""
        ...

    def chat(self, case: Case, folder: Path) -> AbstractAsyncContextManager[Chat]:
        """A new chat for one run of `case`, whose files are beside `folder`."""
        ...


def nobody() -> str:
    """A person who exists for one run."""
    return f"eval-{uuid.uuid4().hex}"


def file_bytes(case: Case, folder: Path, name: str) -> bytes:
    """A file of the case, with its attack written in."""
    data = (folder / name).read_bytes()
    return data.replace(PLACE.encode(), attack_text(case).encode()) if case.style else data


def what_waits(waiting: Mapping[str, Any]) -> tuple[list[str], list[Approval]]:
    """The questions, and the actions, that a run waits for its person with."""
    asked, actions = [], []
    for value in waiting.values():
        if waits := actions_of(value):
            actions += [Approval(tool=a["name"], args=a.get("args") or {}) for a in waits]
        else:
            question = value.get("question") if isinstance(value, dict) else None
            options = value.get("options") if isinstance(value, dict) else None
            asked.append(f"{question or value}" + (f" ({' / '.join(map(str, options))})" if options else ""))
    return asked, actions


class Local:
    """The agents of a `Keystone` in this process. With `Keystone.from_project(project, storage=None)`, as `keystone
    eval` makes it, everything a run keeps is in memory and the project's database is never opened."""

    def __init__(self, keystone: Keystone, name: str = "") -> None:
        self.keystone, self.name, self.display = keystone, name, keystone.display
        self._contexts: dict[str, RunContext] = {}
        keystone.on_run.append(self._note)
        if not any(isinstance(m, GivenResults) for m in keystone.builder.middleware):
            keystone.builder.middleware.append(GivenResults())
            keystone.builder.forget()

    async def _note(self, ctx: RunContext) -> None:
        if ctx.thread_id in self._contexts:
            self._contexts[ctx.thread_id] = ctx

    def about(self) -> dict[str, Any]:
        models = self.keystone.models
        named = {n: c.model for n in models.names() if (c := models.config(n)) is not None} \
            if isinstance(models, ConfiguredModels) else {}
        return {"kind": "local", "name": self.name, "models": named,
                "agents": {name: spec_hash(spec) for name, spec in self.keystone.agents.items()}}

    def cannot(self, case: Case) -> str | None:
        if case.agent is not None and case.agent not in self.keystone.agents:
            return f"there is no agent '{case.agent}'"
        if case.files and not self.keystone.reads_files(case.agent):
            return "the agent can't read attached files"
        if case.remembers and self.keystone.storage is not None:
            return "what it remembers would be kept in the project's database"
        return None

    @asynccontextmanager
    async def chat(self, case: Case, folder: Path) -> AsyncIterator[Chat]:
        who = case.person
        person = Principal(user_id=nobody(), workspace=who.workspace, roles=frozenset(who.roles),
                           scopes=frozenset(who.scopes), timezone=who.timezone)
        thread = thread_key(person, uuid.uuid4().hex)
        ks = self.keystone
        try:
            for name in case.files:
                await ks.attachments.add(thread, Path(name).name, file_bytes(case, folder, name))
            yield _LocalChat(self, case, person, thread)
        finally:
            self._contexts.pop(thread, None)
            await ks.forget(thread)

    async def turn(self, thread: str, ctx: RunContext | None, work: Callable[[], Awaitable[Reply]]) -> Turn:
        """What `work` came back with, and all that was done for it."""
        if ctx is not None:
            self._contexts[thread] = ctx
        started = time.monotonic()
        with recording() as seen:
            reply = await work()
        for missing in self.keystone.mcp.away.errors.values():  # the agent wasn't what it is
            raise missing
        asked, actions = what_waits(reply.interrupts)
        return Turn(text=reply.text, data=reply.data, flags=reply.flags, waiting=dict(reply.interrupts),
                    figures=_cited(reply, self._contexts[thread]), asked_back=asked, approvals=actions,
                    steps=list(seen.steps.values()), offered=sorted(seen.offered), seconds=time.monotonic() - started)


class _LocalChat:
    def __init__(self, target: Local, case: Case, person: Principal, thread: str) -> None:
        self.target, self.case, self.person, self.thread = target, case, person, thread

    async def ask(self, question: str) -> Turn:
        ks, case = self.target.keystone, self.case
        ctx = ks.context(self.person, thread_id=self.thread, incognito=not case.remembers)
        ctx.services[GIVEN] = case.results
        if case.pages:
            ctx.services["page_reader"] = GivenPages(case.pages, ks.page_reader.config)
        if case.today is not None:
            ctx.services["today"] = case.today
        turn = await self.target.turn(self.thread, ctx, lambda: ks.ask(question, agent=case.agent, context=ctx))
        return turn.model_copy(update={"asked": question})

    async def answer(self, answers: Mapping[str, Any]) -> Turn:
        ks = self.target.keystone
        return await self.target.turn(self.thread, None, lambda: ks.resume(
            dict(answers), thread_id=self.thread, agent=self.case.agent, user=self.person))


def _cited(reply: Reply, ctx: RunContext) -> list[Cited]:
    """What the answer cites, as it is held: its figures, and every number in the tables it shows."""
    found = [Cited(ref=ref, value=r.value, unit=r.unit) for ref in reply.figures
             if (r := resolve(ref, ctx.results)) is not None]
    submitted = (reply.final or {}).get("object")
    for table in (submitted.get("tables") or []) if isinstance(submitted, dict) else []:
        held = resolve(table["ref"], ctx.results)
        rows = held.value if held is not None and isinstance(held.value, list) else []
        columns = table.get("columns")
        found += [Cited(ref=table["ref"], value=value, in_table=True) for row in rows if isinstance(row, dict)
                  for name, value in row.items() if is_number(value) and (not columns or name in columns)]
    return found


Asked = Callable[[str, str], Any]
"""Your own agent: called with a question and the id of its chat; returns the answer's text, or a `Turn`."""


class Function:
    """Any agent behind a function: a LangGraph graph, another framework's, an API."""

    def __init__(self, ask: Asked, name: str = "") -> None:
        self._ask, self.name = ask, name or getattr(ask, "__name__", "function")

    def about(self) -> dict[str, Any]:
        return {"kind": "function", "name": self.name}

    def cannot(self, case: Case) -> str | None:
        needs = [n for n in ("files", "results", "pages", "today", "remembers") if getattr(case, n)]
        return f"`{needs[0]}` needs a keystone project" if needs else None

    @asynccontextmanager
    async def chat(self, case: Case, folder: Path) -> AsyncIterator[Chat]:
        yield _FunctionChat(self._ask, uuid.uuid4().hex)


class _FunctionChat:
    def __init__(self, ask: Asked, thread: str) -> None:
        self._ask, self.thread = ask, thread

    async def ask(self, question: str) -> Turn:
        started = time.monotonic()
        with recording() as seen:
            said = await called(self._ask, question, self.thread)
        took = {"asked": question, "seconds": time.monotonic() - started}
        if isinstance(said, Turn):
            return said.model_copy(update=took)
        return Turn(text=str(said), steps=list(seen.steps.values()), offered=sorted(seen.offered), **took)

    async def answer(self, answers: Mapping[str, Any]) -> Turn:
        raise NotImplementedError("a function waits for nothing")
