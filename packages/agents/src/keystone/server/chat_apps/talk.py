"""What happens with a message from a chat app. It is worked on just as a question from any other client: the same
person, chats, checks and limits. Whose account it is comes from the link the person made, never from the message."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from ag_ui.core import ResumeEntry, UserMessage
from fastapi import FastAPI

from keystone.chat_apps import ChatApp, ChatApps, Incoming, Link
from keystone.chat_apps.book import is_code
from keystone.core.errors import KeystoneError, NotFoundError
from keystone.core.hashing import new_id
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.core.turns import Turns
from keystone.server.capabilities import CHAT_APPS, FILES, STEERING, VOICE, features_on, require
from keystone.server.chat_apps.linking import LINK, Linking
from keystone.server.chat_apps.telling import Telling, run_id_of
from keystone.server.chat_apps.waiting import Waits, waiting_in
from keystone.server.chat_state import stop_waiting
from keystone.server.config import one_of, served_agents
from keystone.server.errors import Refused, checked_text
from keystone.server.reaching import Reach
from keystone.server.run import Run, RunBusyError, RunsFullError, log
from keystone.server.starting import Starts, run_input
from keystone.voice import SPOKEN, Voice

if TYPE_CHECKING:
    from keystone.agents import Keystone

STOPPING = "server.stopping"
ALBUM_S = 1.0
"""How long the other files of an album are waited for: each comes as a message of its own."""


@dataclass(frozen=True)
class Caller:
    """Who wrote, and where their messages go."""

    app: ChatApp
    link: Link
    person: Principal
    agent: str
    features: set[str]

    @property
    def account(self) -> str:
        return self.link.account

    @property
    def thread(self) -> str | None:
        """The chat they are in, as it is stored."""
        return thread_key(self.person, self.link.thread) if self.link.thread else None


def _together(album: list[Incoming]) -> Incoming:
    """The files of an album as one message, with what was written under any of them."""
    return replace(album[0], files=tuple(file for one in album for file in one.files),
                   text="\n\n".join(one.text for one in album if one.text))


class Talk:
    def __init__(self, server: FastAPI, chat_apps: ChatApps, starts: Starts, reach: Reach) -> None:
        self.server, self.chat_apps, self.starts, self.reach = server, chat_apps, starts, reach
        self.keystone: Keystone = starts.keystone
        self.runs, self.words = starts.runs, chat_apps.config.words
        self.linking, self.telling = Linking(chat_apps), Telling(self.keystone, chat_apps)
        self._turns = Turns()
        self._albums: dict[tuple[str, str, str], list[Incoming]] = {}
        """The albums that are arriving."""
        self.runs.on_done.append(self._ended)

    async def handle(self, name: str, said: Incoming) -> None:
        """Do what a message asks for, one after another for each account. What goes wrong is told there; only that
        this server is stopping is raised, for the message to be delivered again."""
        app = self.chat_apps.app(name)
        album = (name, said.account, said.album) if said.album is not None else None
        if album in self._albums:
            self._albums[album].append(said)
            return
        if album is not None:
            self._albums[album] = [said]
        async with self._turns.of((name, said.account)):
            if album is not None:
                await asyncio.sleep(ALBUM_S)
                said = _together(self._albums.pop(album))
            try:
                if not said.private:
                    if said.pressed is None:
                        await app.leave(said.chat, self.words.private_only)
                    return
                await self._handle(app, name, said)
            except Exception as exc:
                if getattr(exc, "code", None) == STOPPING:
                    raise
                await self.failed(app, said.account, exc)

    async def failed(self, app: ChatApp, account: str, exc: Exception) -> None:
        if isinstance(exc, Refused):
            reason = exc.reason
        elif isinstance(exc, KeystoneError):
            reason = exc.message
        else:
            log.exception("a message from a chat app could not be worked on", exc_info=exc)
            reason = self.words.unexpected
        try:
            await app.send(account, self.words.failed.format(reason=reason))
        except KeystoneError as again:
            log.warning("a chat app could not be told what went wrong: %s", again)

    async def _handle(self, app: ChatApp, name: str, said: Incoming) -> None:
        link = await (await self.chat_apps.store()).link(name, said.account)
        command, _, rest = said.text.strip().partition(" ")
        command = command.partition("@")[0].lower() if command.startswith("/") else ""
        if said.pressed is not None and said.pressed.startswith(LINK):
            await self.linking.pressed(name, said, said.pressed.removeprefix(LINK))
        elif command in ("/start", "/link") and rest.strip():
            await self.linking.offer(name, said, rest.strip())
        elif link is None and is_code(said.text.strip()):
            await self.linking.offer(name, said, said.text.strip())
        elif link is None:
            await app.send(said.account, self.words.hello)
        elif command == "/unlink":  # also for one who can't sign in any more
            await self.linking.end(link)
        elif (caller := await self._caller(app, name, link)) is None:
            await app.send(said.account, self.words.signed_out)
        elif said.pressed is not None:
            await self._pressed(caller, said)
        elif command:
            await self._command(caller, command)
        else:
            await self._said(caller, said)

    async def _caller(self, app: ChatApp, name: str, link: Link) -> Caller | None:
        """The person as the project's sign-in knows them now; None when they must sign in again."""
        person = await self.starts.person(link.person)
        if person is None or person.hashed_id() != link.owner:
            return None
        await self.keystone.refresh()
        config = self.server.state.config
        require(self.server, CHAT_APPS, person)
        agent = one_of(served_agents(self.keystone, config), self.chat_apps.agent(name))
        return Caller(app, link, person.model_copy(update={"channel": name}), agent,
                      features_on(self.keystone, config, person))

    # what they do

    async def _command(self, caller: Caller, command: str) -> None:
        if command == "/new":
            await (await self.chat_apps.store()).move(caller.link, None)
            await caller.app.send(caller.account, self.words.new)
        elif command == "/stop":
            await caller.app.send(caller.account, self.words.stopped if await self._stopped(caller)
                                  else self.words.nothing_runs)
        else:
            await caller.app.send(caller.account, self.words.help)

    async def _stopped(self, caller: Caller) -> bool:
        if caller.thread is None:
            return False
        if (running := await self.runs.running(caller.thread)) is not None:
            return await self.reach.cancel(running.key)
        if not await self._waiting(caller):
            return False
        await stop_waiting(self.keystone, caller.agent, caller.thread)
        return True

    async def _waiting(self, caller: Caller) -> list[Waits]:
        if caller.thread is None or await self.runs.running(caller.thread) is not None:
            return []
        return await waiting_in(self.keystone, caller.agent, caller.thread, self.chat_apps.config)

    async def _said(self, caller: Caller, said: Incoming) -> None:
        await self.server.state.pace.ask(caller.person)
        text = said.text.strip()
        if said.voice is not None:
            heard = await self._heard(caller, said)
            if heard is None:
                return
            text = f"{heard}\n\n{text}".strip()
        thread_id = await self._chat(caller)
        if said.files:
            if FILES not in caller.features or not self.keystone.reads_files(caller.agent):
                await caller.app.send(caller.account, self.words.no_files)
                return
            names = await self._attached(caller, thread_id, said)
            text = text or self.words.attached.format(names=names)
        if not text:  # a sticker, a place on the map: nothing to work on
            await caller.app.send(caller.account, self.words.help)
            return
        text = checked_text(text, self.server.state.config.max_question_chars)
        thread = thread_key(caller.person, thread_id)
        if await self.runs.running(thread) is not None:
            taken = STEERING in caller.features and await self.reach.steer(thread, text)
            await caller.app.send(caller.account, self.words.noted if taken else self.words.busy)
            return
        run_id = run_id_of(caller.link.app, f"{caller.account} {said.id}", spoken=said.voice is not None)
        if waiting := await self._waiting(caller):
            answer, told = waiting[0].written(text)
            if answer is not None:
                await self._resume(caller, run_id, waiting[0], answer)
            else:
                await caller.app.send(caller.account, told)
            return
        await self._ask(caller, thread_id, run_id, text, spoken=said.voice is not None)

    async def _heard(self, caller: Caller, said: Incoming) -> str | None:
        """What a voice message says; None once they were told that nothing can be made of it."""
        voice: Voice | None = self.keystone.services.get("voice")
        if voice is None or VOICE not in caller.features or not voice.can_hear or said.voice is None:
            await caller.app.send(caller.account, self.words.no_voice)
            return None
        await caller.app.working(caller.account)
        heard = await voice.hear(await caller.app.fetch(said.voice, voice.config.max_bytes), said.voice.media_type)
        if not heard.text:
            await caller.app.send(caller.account, self.words.not_heard)
            return None
        if self.chat_apps.config.show_heard:
            await caller.app.send(caller.account, self.words.heard.format(text=heard.text))
        return heard.text

    async def _chat(self, caller: Caller) -> str:
        """The chat they are in; a new one after `/new`, and when it was deleted elsewhere."""
        if caller.link.thread and caller.thread and not await self.starts.chats.store.deleted(caller.thread):
            return caller.link.thread
        thread_id = f"{caller.link.app}-{new_id()}"
        await (await self.chat_apps.store()).move(caller.link, thread_id)
        return thread_id

    async def _attached(self, caller: Caller, thread_id: str, said: Incoming) -> str:
        store = self.keystone.attachments
        for file in said.files:
            await store.add(thread_key(caller.person, thread_id), file.name,
                            await caller.app.fetch(file, store.config.max_bytes))
        return ", ".join(file.name for file in said.files)

    async def _ask(self, caller: Caller, thread_id: str, run_id: str, text: str, *, spoken: bool = False) -> None:
        if await self.keystone.model_down(caller.agent):
            await caller.app.send(caller.account, self.words.no_model)
            return
        question = UserMessage(id=f"{run_id}-m", role="user", content=text)
        await self._start(caller, run_input(thread_id, run_id, question, props={SPOKEN: True} if spoken else None))

    async def _start(self, caller: Caller, asked: Any) -> None:
        try:
            run = await self.starts.asked(caller.agent, caller.person, asked)
        except (RunBusyError, RunsFullError):
            await caller.app.send(caller.account, self.words.busy)
        except Refused as exc:
            if exc.code != "run.id_used":  # else the app delivered the message twice
                raise
        else:
            self.telling.beside.start(self.telling.working(caller.app, caller.account, run))

    async def _pressed(self, caller: Caller, said: Incoming) -> None:
        """A button answers the question it was made for, while that still waits, and no other."""
        _, key, chosen, thread = [*(said.pressed or "").split(":", 3), "", "", ""][:4]
        if thread:  # they may have begun a new chat since they were asked
            caller = replace(caller, link=caller.link.model_copy(update={"thread": thread}))
        there = next((waits for waits in await self._waiting(caller) if waits.key == key), None)
        answer, note = there.pressed(chosen) if there else (None, self.words.answered_already)
        if there and answer is not None:
            await self._resume(caller, run_id_of(caller.link.app, f"{caller.account} {said.id}"), there, answer)
        await caller.app.settle(said, note)

    async def _resume(self, caller: Caller, run_id: str, waits: Waits, answer: Any) -> None:
        await self._start(caller, run_input(caller.link.thread or "", run_id, resume=[
            ResumeEntry(interrupt_id=waits.id, status="resolved", payload=answer)]))

    # what comes of it

    async def _ended(self, run: Run) -> None:
        there = self.telling.asked_there(run)
        if there is not None:
            self.telling.beside.start(self._tell(run, *there))

    async def _tell(self, run: Run, name: str, spoken: bool) -> None:
        link = await self.telling.whom(run, name)
        if link is None:  # unlinked meanwhile: the answer is in the chat where they are signed in
            return
        try:
            await self.telling.ended(run, link, spoken=spoken)
            if run.outcome == "finished" and run.unread:
                await self._ask_unread(run, name, link)
        except Exception as exc:
            log.warning("an answer could not be told in %s: %s", name, exc, exc_info=not isinstance(exc, KeystoneError))

    async def _ask_unread(self, run: Run, name: str, link: Link) -> None:
        """What they wrote too late to be taken into account is their next question."""
        caller = await self._caller(self.chat_apps.app(name), name, link)
        if caller is None:
            return
        try:
            for letter in run.unread:
                await self.starts.chats.queues.drop_unread(run.key[0], letter.id)
        except NotFoundError:  # asked or dropped already where they are signed in
            return
        text = "\n\n".join(letter.text for letter in run.unread)
        await self._ask(caller, public_thread(run.key[0]), run_id_of(name, f"unread {run.unread[0].id}"), text)
