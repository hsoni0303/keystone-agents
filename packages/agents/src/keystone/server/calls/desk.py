"""The calls of a server. A person who is signed in gets a ticket; whoever brings it, once and soon, is that person on
the line. The line is a WebSocket here (`keystone.server.calls`); one of your own is given to `take` with a ticket."""

from __future__ import annotations

import asyncio
import secrets
import time
import uuid
from functools import partial
from typing import TYPE_CHECKING

from fastapi import FastAPI
from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.hashing import new_id, secret_hash
from keystone.core.principal import Principal, kept_person
from keystone.core.strict import Strict
from keystone.models import reply
from keystone.server.calls.work import ChatWork
from keystone.server.config import one_of, served_agents
from keystone.server.errors import Refused
from keystone.server.reaching import Reach
from keystone.server.run import log
from keystone.server.starting import Starts
from keystone.storage import CallsHere, CallStore, LastingCalls, StorageError
from keystone.storage.shared import StoreInUse
from keystone.voice import Call, CallsConfig, Judged, Line, Ready, SpeechError, Voice

if TYPE_CHECKING:
    from keystone.agents import Keystone

STILL_S = 1.0
"""How often a call looks whether it may go on."""
GONE_S = 15.0
"""A call that did not say so for so long is over: its server is gone."""


class Asked(Strict):
    """The call a person wants."""

    thread_id: str | None = Field(default=None, max_length=200, description="the chat it goes on with (default: new)")
    agent: str | None = Field(default=None, description="who is called (default: the first one served)")
    language: str | None = Field(default=None, description=(
        "the one it begins in (default: the first of `voice.languages`); it then follows theirs"))
    voice: str | None = Field(default=None, description="who speaks, of `GET /speech` (default: the project's)")
    incognito: bool = Field(default=False, description="nothing remembered is read in the chat, nor anything kept")


class NoTicketError(KeystoneError):
    code = "call.no_ticket"


class Calls:
    def __init__(self, app: FastAPI, starts: Starts, reach: Reach) -> None:
        self.app, self.starts, self.reach = app, starts, reach
        self.keystone: Keystone = starts.keystone
        self.voice: Voice = self.keystone.service("voice", Voice)
        self.store: StoreInUse[CallStore] = StoreInUse(self.keystone, None, CallsHere, LastingCalls)
        self.ready = Ready(self.voice)
        self._came: dict[str, tuple[Principal, float]] = {}
        """Who came with a token: it is never written down, so their call begins on this server."""

    @property
    def config(self) -> CallsConfig:
        return self.voice.config.calls or CallsConfig()

    def may_call(self, agent: str) -> bool:
        return self.voice.can_call and (self.config.agents is None or agent in self.config.agents)

    async def ticket(self, person: Principal, asked: Asked) -> tuple[str, Asked]:
        """A ticket for this call, and the call with nothing left open. It is shown once: only its hash is kept."""
        languages = self.voice.config.languages
        if asked.language and languages and asked.language not in languages:
            raise SpeechError(f"'{asked.language}' is not spoken here", fix=f"one of {', '.join(languages)}")
        self.voice.voice(asked.voice, asked.language or "")
        first = self.config.agents[0] if self.config.agents else None
        agent = one_of(served_agents(self.keystone, self.app.state.config), asked.agent or first)
        if self.config.agents is not None and agent not in self.config.agents:
            raise Refused(403, "call.not_this_agent", f"{agent} can't be called: write to it")
        if asked.thread_id:
            await self.starts.chats.refuse_deleted(person, asked.thread_id)
        thread_id = asked.thread_id or f"call-{new_id()}"
        asked = asked.model_copy(update={"agent": agent, "thread_id": thread_id})
        id, made, holds = uuid.uuid4().hex, secrets.token_urlsafe(32), self.config.ticket_seconds
        if person.token is not None:
            now = time.monotonic()
            self._came = {i: came for i, came in self._came.items() if came[1] > now}
            self._came[id] = person, now + holds
        await (await self.store()).allow(id, person.hashed_id(), secret_hash(made),
                                         {**kept_person(person), "asked": asked.model_dump()}, holds)
        return made, asked

    async def take(self, ticket: str, line: Line) -> str:
        """Talk on this line with whom the ticket is for, until one of them ends it. Why it ended: `hung_up`, `quiet`,
        `time`, `failed`, `another` (they began a new one), `signed_out`, or `stopping` (this server is; call again).
        `NoTicketError` when the ticket is nobody's, was used, or is too old."""
        store = await self.store()
        begun = await store.begin(secret_hash(ticket), GONE_S)
        if begun is None:
            raise NoTicketError("this ticket is not valid any more", fix="get a new one, and call at once")
        id, kept = begun
        came, asked = self._came.pop(id, None), Asked.model_validate(kept["asked"])
        try:
            person = came[0] if came else await self.starts.person(kept)
            if person is None:
                raise NoTicketError("this ticket is for the server that gave it", fix="call that server, or give the "
                                    "server's auth provider `again`")
            return await self._talk(id, person, asked, line)
        finally:
            try:
                await store.end(id)
            except StorageError as exc:
                log.warning("the end of a call could not be kept: %s", exc)

    async def _asked(self, person: str, task: str, said: str, form: type[Judged]) -> Judged:
        """A quick question to the model of `voice.calls.model`, in the person's turn."""
        calls = self.voice.config.calls or CallsConfig()
        return await reply(self.keystone.models, calls.model, task, said, form, person=person, effort="low",
                           priority="talking")

    async def _talk(self, id: str, person: Principal, asked: Asked, line: Line) -> str:
        work = ChatWork(self.app, self.starts, self.reach, person, agent=str(asked.agent),
                        thread_id=str(asked.thread_id), incognito=asked.incognito,
                        in_parts=self.voice.config.answers.in_parts)
        ask = partial(self._asked, person.hashed_id())
        call = Call(self.voice, line, work, ask=ask, language=asked.language, by=asked.voice, ready=self.ready)
        began = time.monotonic()
        log.info("a call of %s began", person.hashed_id())
        await line.show("ready", thread_id=asked.thread_id, agent=asked.agent, language=call.language,
                        plays=self.voice.tts.rate)
        parts = [asyncio.create_task(part) for part in (call.run(), self._still(id), _out(work))]
        try:
            done, _ = await asyncio.wait(parts, return_when=asyncio.FIRST_COMPLETED)
            why = next(part for part in parts if part in done).result()
        finally:
            for part in parts:
                part.cancel()
            await asyncio.gather(*parts, return_exceptions=True)
        log.info("a call of %s ended after %.0f seconds: %s", person.hashed_id(), time.monotonic() - began, why)
        await line.show("ended", why=why)
        return why

    async def _still(self, id: str) -> str:
        """Ends when the call may not go on: its person began another, or the server stops."""
        store = await self.store()
        while not self.starts.runs.stopping:
            try:
                if not await store.goes_on(id, self.config.most, GONE_S):
                    return "another"
            except StorageError as exc:
                log.warning("whether a call goes on could not be read: %s", exc)
            await asyncio.sleep(STILL_S)
        return "stopping"


async def _out(work: ChatWork) -> str:
    await work.signed_out.wait()
    return "signed_out"
