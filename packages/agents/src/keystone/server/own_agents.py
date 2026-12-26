"""The agents a person made, over HTTP, only for them: `GET/POST /own-agents`, `GET/PATCH/DELETE /own-agents/{id}`,
`GET /own-agents/about`, `POST /own-agents/describe`, `POST /own-agents/when`, `POST /own-agents/try`,
`POST /own-agents/{id}/jobs`, its chats
(`GET /own-agents/{id}/threads`, `GET/PUT /threads/{thread_id}/own-agent`) and files (`GET/POST
/own-agents/{id}/files`, `GET/DELETE /own-agents/{id}/files/{file_id}`). And whom of the project's team they do without:
`GET /team`, `DELETE/PUT /team/{id}`."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from keystone.core.principal import Principal, thread_key
from keystone.core.standing import News, StandingAgent
from keystone.core.strict import Strict
from keystone.documents import Attachment
from keystone.own_agents import OwnAgentError, OwnAgents, OwnDraft
from keystone.own_agents.book import home_of
from keystone.own_agents.describing import Described, described
from keystone.server.assistant import lasting
from keystone.server.capabilities import FILES, OWN_AGENTS, require, requires
from keystone.server.chat_state import public_chat
from keystone.server.chats import Chats, ChatSummary
from keystone.server.errors import body_within, refuse_with
from keystone.server.files import sent_as_file
from keystone.server.messages import Messages
from keystone.server.paging import Paged
from keystone.server.standing import settings_from
from keystone.server.starting import Starts
from keystone.standing import Standing
from keystone.standing.trying import Tried
from keystone.storage import OwnAgent

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(OWN_AGENTS))]
LOOKED_AT = 50
"""Chats of one that are looked at for how it stands, the last begun first."""
LAST_WORDS = 300
"""Characters of what was said last with one, for a list of them."""
KEPT = 1_000
"""Lasting chats whose last words are remembered, so that a list does not read them all again."""


class Job(Strict):
    """What it does by itself: as `POST /standing` takes it, without the agent."""

    goal: str
    trigger: dict[str, Any]
    name: str | None = None
    tell: str = "changes"
    asks: bool = False
    depth: str | None = None


class New(OwnDraft):
    jobs: list[Job] = Field(default_factory=list)


class Changed(Strict):
    name: str | None = None
    does: str | None = None
    label: str | None = None
    instructions: str | None = None
    tools: list[str] | None = None
    depth: str | None = None
    look: str | None = None
    members: list[str] | None = None


class Question(OwnDraft):
    question: str


class When(BaseModel):
    trigger: dict[str, Any]


class Whose(BaseModel):
    agent: str


async def _key(id: str, person: Person, request: Request) -> str:
    """What the files given to one are kept under, for its person only."""
    book: OwnAgents = request.app.state.keystone.services["own_agents"]
    return book.key(person, (await book.get(person, id)).id)


Key = Annotated[str, Depends(_key)]


def stands(jobs: list[StandingAgent], chats: list[ChatSummary]) -> str:
    """How one is, in a word: what its person must see first comes first."""
    said = {c.status for c in chats} | {j.state for j in jobs}
    if said & {"waiting", "proposed"}:
        return "waits"
    # one that something else than its person stopped is in trouble too
    if any(j.trouble or (j.state == "paused" and j.paused and j.paused.why not in ("person", "all")) for j in jobs):
        return "trouble"
    return next((word for word in ("working", "on", "paused") if word in said), "ready")


class Views:
    """The agents and their jobs, as their person's app is shown them."""

    def __init__(self, book: OwnAgents, standing: Standing, chats: Chats) -> None:
        self.book, self.standing, self.chats = book, standing, chats
        self._said: OrderedDict[str, tuple[object, dict[str, Any] | None]] = OrderedDict()
        """What was said last in the lasting chats read before, each with the state it was read in."""

    def job(self, job: StandingAgent) -> dict[str, Any]:
        return {"id": job.id, "name": job.name, "goal": job.goal, "runs": self.standing.words(job), "state": job.state,
                "trouble": job.trouble, "next_at": job.next_at, "thread_id": job.chat}

    async def last(self, thread: str, jobs: list[StandingAgent], news: list[News]) -> dict[str, Any] | None:
        """What was said last in its lasting chat, or told there by one of its jobs: `{text, at}`."""
        chat, run = await asyncio.gather(self.chats.store.get(thread), self.chats.runs.latest(thread))
        now = (chat.updated_at, run.key, run.outcome) if chat and run else None
        if now is None or self._said.get(thread, (None,))[0] != now:
            text = await self._last_answer(thread) if chat and run else ""
            self._said[thread] = now, {"text": text, "at": chat.updated_at} if chat and text else None
            while len(self._said) > KEPT:
                self._said.popitem(last=False)
        said, its = self._said[thread][1], {job.id for job in jobs}
        one = next((n for n in news if n.agent in its), None)
        told = {"text": one.text[:LAST_WORDS], "at": one.at} if one else None
        return told if told and (not said or told["at"] > said["at"]) else said

    async def _last_answer(self, thread: str) -> str:
        messages = (await public_chat(self.book.keystone, self.book.entry, thread))["messages"]
        said = (str(m.content) for m in reversed(messages) if m.role == "assistant" and m.content)
        return next(said, "")[:LAST_WORDS]

    async def one(self, person: Principal, made: OwnAgent, jobs: list[StandingAgent],
                  news: list[News] | None = None) -> dict[str, Any]:
        thread = await self.chats.lasting(person, home_of(made.id))
        if news is None:
            news = await self.standing.news(person) if jobs else []
        return made.model_dump(mode="json", exclude={"owner"}) | {
            "thread_id": thread, "last": await self.last(thread_key(person, thread), jobs, news),
            "state": stands(jobs, await self.chats_of(made.id)), "jobs": [self.job(j) for j in jobs]}

    async def every(self, person: Principal) -> list[dict[str, Any]]:
        there, jobs, news = await asyncio.gather(self.book.all(person), self.book.jobs(person),
                                                 self.standing.news(person))
        whose = await self.book.whose(person, [j.chat for j in jobs])
        return await asyncio.gather(*(self.one(person, a, [j for j in jobs if whose[j.chat] == a.id], news)
                                      for a in there))

    async def chats_of(self, id: str) -> list[ChatSummary]:
        found = await (await self.book.store()).chats(id, limit=LOOKED_AT)
        return await self.summaries([thread for _, thread in found])

    async def summaries(self, threads: list[str]) -> list[ChatSummary]:
        there = await asyncio.gather(*(self.chats.store.get(thread) for thread in threads))
        return await self.chats.summaries([c for c in there if c is not None])

    async def asked(self, person: Principal, job: Job, name: str) -> dict[str, Any]:
        """A job as it is kept: what it watches is read from the chat that holds it."""
        return job.model_dump() | {"name": job.name or name, "trigger": await settings_from(
            self.standing, person, self.book.entry, job.trigger)}


def own_agent_routes(app: FastAPI, keystone: Keystone, chats: Chats, starts: Starts) -> None:
    """`OwnAgents` made for the Keystone before are used."""
    book: OwnAgents = keystone.service("own_agents", OwnAgents)
    standing: Standing = keystone.services["standing"]
    refuse_with(app, 422, OwnAgentError)
    if book:
        channels = keystone.services["channels"]
        channels.own, channels.removed = book.workers, book.removed
        channels.on_open.append(book.follow)
        standing.on_proposed.append(book.proposed)
        starts.messages = Messages(keystone, chats, book)
        chats.whose = lambda threads: _whose(book, threads)

    views = Views(book, standing, chats)
    _about_routes(app, keystone, views)
    _agent_routes(app, views)
    _chat_routes(app, views)
    _file_routes(app, book)
    if book.config.team:
        _team_routes(app, keystone, book)


def _agent_routes(app: FastAPI, views: Views) -> None:
    book = views.book

    @app.get("/own-agents")
    async def listed(person: Person) -> dict[str, Any]:
        return {"most": book.config.most, "agents": await views.every(person)}

    @app.post("/own-agents", status_code=201)
    async def make(body: New, person: Person) -> dict[str, Any]:
        """With its `jobs`, all of it or nothing."""
        jobs = [await views.asked(person, job, body.name) for job in body.jobs]
        made = await book.make(person, OwnDraft(**body.model_dump(exclude={"jobs"})), jobs)
        return await views.one(person, made, await book.jobs(person, made.id))

    @app.get("/own-agents/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return await views.one(person, await book.get(person, id), await book.jobs(person, id))

    @app.patch("/own-agents/{id}")
    async def change(id: str, body: Changed, person: Person) -> dict[str, Any]:
        made = await book.change(person, id, body.model_dump(exclude_none=True))
        return await views.one(person, made, await book.jobs(person, id))

    @app.delete("/own-agents/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        """With its jobs, its files and what it remembered. What it works on is stopped; its chats stay."""
        there = await views.chats_of((await book.get(person, id)).id)
        working = [c for c in there if c.status in ("working", "waiting")]
        await book.delete(person, id)
        for chat in working:
            if chat.run_id is not None:
                await views.chats.reach.cancel((thread_key(person, chat.id), chat.run_id))
        return {"deleted": True}

    @app.post("/own-agents/{id}/jobs", status_code=201)
    async def add_job(id: str, body: Job, person: Person) -> dict[str, Any]:
        """Changed, paused and deleted like any standing agent, under `/standing/{id}`."""
        made = await book.get(person, id)
        return views.job(await book.add_job(person, id, await views.asked(person, body, made.name)))


def _about_routes(app: FastAPI, keystone: Keystone, views: Views) -> None:
    book, standing = views.book, views.standing

    @app.get("/own-agents/about")
    async def about(person: Person) -> dict[str, Any]:
        """What a form for a new one needs."""
        await keystone.prepare()  # its tools may stand on a server that was not there yet
        spec = keystone.agents[book.entry]
        return {"entry": book.entry, "most": book.config.most, "instructions_chars": book.config.instructions_chars,
                "depths": list(keystone.builder.depths), "feeds": list(standing.feeds),
                "works_alone": book.entry in standing.entries(),
                "tools": [{"name": name, "label": spec.labels.get(name, name.replace("_", " ").capitalize()),
                           "about": what} for name, what in book.choices().items()],
                "ready": [one.model_dump(mode="json", exclude_unset=True) for one in book.config.ready]}

    @app.post("/own-agents/describe")
    async def describe(body: Described, person: Person, timezone: str = "UTC") -> dict[str, Any]:
        """A new one, or a change, from what the person says of it: `{agent, job, question}`. Nothing is kept yet; a
        `question` is answered with another call, that has it and what came back as `before`."""
        return await described(book, person, body, timezone)

    @app.post("/own-agents/when")
    async def when(body: When, person: Person) -> dict[str, Any]:
        """When a job would run, before it is kept. 422 when it can't."""
        seen = await book.check_job(person, {"name": "?", "goal": "?", "trigger": await settings_from(
            standing, person, book.entry, body.trigger)})
        return {"runs": standing.words(seen), "next_at": seen.next_at, "warnings": seen.warnings}

    @app.post("/own-agents/try")
    async def try_out(body: Question, person: Person) -> Tried:
        """A draft answers once. Nothing is kept; what it would change or send is listed, not done."""
        return await book.try_out(person, OwnDraft(**body.model_dump(exclude={"question"})), body.question)


async def _whose(book: OwnAgents, threads: list[str]) -> dict[str, str]:
    return await (await book.store()).of(threads)


def _chat_routes(app: FastAPI, views: Views) -> None:
    book, chats = views.book, views.chats

    @app.get("/own-agents/{id}/threads")
    async def in_it(id: str, person: Person, page: Paged) -> dict[str, Any]:
        """Its chats as `GET /threads` lists them, the last begun first."""
        await book.get(person, id)
        found, more = await page.of(partial((await book.store()).chats, id), lambda c: c)
        return {"threads": await views.summaries([thread for _, thread in found]), "next": more}

    @app.get("/own-agents/{id}/chat")
    async def its_chat(id: str, person: Person) -> dict[str, Any]:
        """The one lasting chat with it, as `GET /assistant` gives that of the assistant: what was said there, and what
        its jobs told."""
        made = await book.get(person, id)
        jobs = {job.id for job in await book.jobs(person, id)}
        news = [n for n in await views.standing.news(person) if n.agent in jobs]
        name = home_of(made.id)
        await book.belongs(person, await chats.lasting(person, name), made.id)
        return await lasting(book.keystone, chats, person, book.entry, name, news)

    @app.get("/threads/{thread_id}/own-agent")
    async def whose(thread_id: str, person: Person) -> dict[str, Any]:
        """`gone`: it was deleted, and answers no more."""
        id = (await book.whose(person, [thread_id])).get(thread_id)
        gone = id is not None and id not in {a.id for a in await book.all(person)}
        return {"thread_id": thread_id, "agent": id, "entry": book.entry, "gone": gone}

    @app.put("/threads/{thread_id}/own-agent")
    async def put(thread_id: str, body: Whose, person: Person) -> dict[str, Any]:
        """Before the chat's first question, which goes to `entry`. A chat stays with one agent."""
        await chats.refuse_deleted(person, thread_id)
        await book.get(person, body.agent)
        there = await chats.store.get(thread_key(person, thread_id))
        if there is not None and (await book.whose(person, [thread_id])).get(thread_id) != body.agent:
            raise OwnAgentError("this chat has begun with another agent", fix="start a new chat")
        await book.belongs(person, thread_id, body.agent)
        return {"thread_id": thread_id, "agent": body.agent, "entry": book.entry, "gone": False}


def _file_routes(app: FastAPI, book: OwnAgents) -> None:
    store = book.files

    @app.get("/own-agents/{id}/files")
    async def files(key: Key) -> list[Attachment]:
        return store.list(key)

    @app.post("/own-agents/{id}/files", status_code=201)
    async def add(name: str, request: Request, key: Key, person: Person) -> Attachment:
        """The file is the request's body, as for a file attached to a chat."""
        require(app, FILES, person)
        return await store.add(key, name, await body_within(request, store.config.max_bytes, "files.refused", "a file"))

    @app.get("/own-agents/{id}/files/{file_id}")
    async def download(file_id: str, key: Key) -> FileResponse:
        return sent_as_file(store, key, file_id)

    @app.delete("/own-agents/{id}/files/{file_id}")
    async def remove(file_id: str, key: Key) -> Attachment:
        return store.remove(key, file_id)


def _team_routes(app: FastAPI, keystone: Keystone, book: OwnAgents) -> None:
    async def shown(person: Principal) -> list[dict[str, Any]]:
        gone = await book.removed(person)
        return [{"id": name, "label": keystone.label(name), "description": keystone.agents[name].description,
                 "works_for": leads, "removed": name in gone} for name, leads in book.team().items()]

    @app.get("/team")
    async def team(person: Person) -> list[dict[str, Any]]:
        """The project's agents that others give work to, and which of them this person does without."""
        return await shown(person)

    @app.delete("/team/{id}")
    async def without(id: str, person: Person) -> list[dict[str, Any]]:
        """It gets no more work for this person, and doesn't answer them."""
        await book.remove(person, id)
        return await shown(person)

    @app.put("/team/{id}")
    async def back(id: str, person: Person) -> list[dict[str, Any]]:
        await book.remove(person, id, back=True)
        return await shown(person)
