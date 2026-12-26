"""The chat a call belongs to. What is said is asked there like any other question of the person: the same agents,
checks, limits and history, and their screen shows it. Runs that begin there without the call are told in it too."""

from __future__ import annotations

import asyncio
import contextlib
import re
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ag_ui.core import BaseEvent, CustomEvent, EventType, ResumeEntry, UserMessage
from fastapi import FastAPI, HTTPException

from keystone.core.errors import KeystoneError, NotFoundError
from keystone.core.principal import Principal, kept_person, thread_key
from keystone.core.question import actions_of
from keystone.core.state import IN_PARTS
from keystone.server.capabilities import CALLS, STEERING, features_on, require
from keystone.server.chat_state import public_chat, stop_waiting
from keystone.server.errors import Refused, checked_text, no_model
from keystone.server.reaching import Reach
from keystone.server.run import Run, RunBusyError, RunKey
from keystone.server.starting import Starts, run_input
from keystone.storage import RunRecord
from keystone.voice import INTERRUPTED, SPOKEN, News, Waiting
from keystone.voice.calls.meaning import plain

if TYPE_CHECKING:
    from keystone.agents import Keystone

LOOK_S = 1.0
"""How often it is looked whether something runs in the chat that was begun elsewhere."""
JSON_BLOCK = re.compile(r"```json\n.*?\n```", re.DOTALL)
UNHEARD = re.compile(r"[\[\]<>`|\\*#]|://")
"""What a voice leaves out, as the address behind a link: nobody approves what they were not told."""
MOST_HEARD = 300
"""Letters of an action's arguments that are read out before it is approved."""


class CallError(KeystoneError):
    """What the server refused, as a call is told it."""

    def __init__(self, exc: Refused) -> None:
        super().__init__(exc.reason, fix=exc.detail.get("fix") if isinstance(exc.detail, dict) else None)
        self.code = exc.code


@contextlib.contextmanager
def told_to_the_call() -> Iterator[None]:
    try:
        yield
    except Refused as exc:
        raise CallError(exc) from exc


def in_words(action: dict[str, Any]) -> str:
    """An action as the person reads it before they decide, with its arguments in words instead of JSON. Arguments that
    can't be followed by ear stay as they are, for the screen."""
    args, name = action.get("args") or {}, str(action["name"])
    shown = str(action.get("description") or f"```json\n{args}\n```").replace(name, name.replace("_", " "))
    said = ". ".join(f"{key.replace('_', ' ')}: {value}" for key, value in args.items())
    if len(said) > MOST_HEARD or UNHEARD.search(said) or not all(
            isinstance(value, str | int | float) for value in args.values()):
        return shown
    return JSON_BLOCK.sub(lambda _: said, shown)


def asked_of(waiting: dict[str, Any]) -> Waiting:
    """What a chat waits for, as it can be asked aloud. What only the person may agree to is decided like an action."""
    value = waiting["value"]
    if actions := actions_of(value):
        return Waiting(waiting["id"], "\n\n".join(map(in_words, actions)), action=True, by_voice=len(actions) == 1)
    about = value if isinstance(value, dict) else {"question": str(value)}
    options, theirs = tuple(map(str, about.get("options") or ())), bool(about.get("themselves"))
    yes_or_no = theirs and len(options) == 2
    return Waiting(waiting["id"], str(about.get("question") or ""), options, action=yes_or_no,
                   secret=bool(about.get("secret")), by_voice=yes_or_no or not theirs)


def payload_of(waiting: dict[str, Any], answer: str | bool) -> Any:
    """The answer in the form the chat waits for."""
    if isinstance(answer, bool):
        if actions := actions_of(waiting["value"]):
            return {"decisions": [{"type": "approve" if answer else "reject"}] * len(actions)}
        return asked_of(waiting).options[0 if answer else 1]
    return next((option for option in asked_of(waiting).options if plain(option) == plain(answer)), answer)


@dataclass
class _Heard:
    """What a call makes of the events of a run."""

    label: Callable[[str], str]
    added: list[str]
    """What was given to the run in the call."""
    answer: str = ""
    failed: str = ""
    unread: dict[str, str] = field(default_factory=dict)
    """What of that no agent read, by its id."""

    def take(self, event: BaseEvent) -> News | None:
        if event.type == EventType.RUN_ERROR:
            self.failed = str(getattr(event, "message", ""))
        if not isinstance(event, CustomEvent) or not isinstance(event.value, dict):
            return None
        data = event.value.get("data") or {}
        if event.name == "keystone.delegation.started":
            return News("member", self.label(data["member"]))
        if event.name == "keystone.answer.part":
            return News("part", data["text"])
        if event.name == "keystone.answer":
            self.answer = data["text"]
        elif event.name == "keystone.steer.unread" and data["text"] in self.added:
            self.unread[data["id"]] = data["text"]
        return None


class ChatWork:
    """`voice.Work` on a chat of a person."""

    def __init__(self, app: FastAPI, starts: Starts, reach: Reach, person: Principal, *, agent: str, thread_id: str,
                 incognito: bool = False, in_parts: bool = False) -> None:
        self.app, self.starts, self.reach, self.runs = app, starts, reach, starts.runs
        self.keystone: Keystone = starts.keystone
        self.person, self.agent, self.thread_id = person, agent, thread_id
        self.thread = thread_key(person, thread_id)
        self.incognito, self.in_parts = incognito, in_parts
        self.signed_out = asyncio.Event()
        self._run: Run | RunRecord | None = None
        self._begun = asyncio.Event()
        self._added: dict[RunKey, list[str]] = {}

    @property
    def going(self) -> bool:
        return self._run is not None and self._run.outcome is None

    async def news(self) -> AsyncIterator[News]:
        last = await self.runs.latest(self.thread)
        if last is not None and last.outcome is None:
            self._run = last
        elif waits := await self._waits():
            yield News("waits", waiting=asked_of(waits[0]))
        told = last.key if last is not None and self._run is None else None
        while True:
            if self._run is None:
                self._begun.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._begun.wait(), LOOK_S)
            run = self._run or await self.runs.latest(self.thread)  # it may have begun, and ended, elsewhere
            if run is not None and run.key != told:
                self._run, told = self._run or run, run.key
                async for news in self._of(run):
                    yield news

    async def _of(self, run: Run | RunRecord) -> AsyncIterator[News]:
        """What happens in a run, until it ends on whichever server. The next one may be there before all is told."""
        yield News("began")
        heard = _Heard(self.keystone.label, self._added.setdefault(run.key, []))
        now: Run | RunRecord | None = run
        seen = 0
        while now is not None:
            async for item in self.runs.follow(now, seen):
                if item is not None:
                    seen = item[0]
                    if (news := heard.take(item[1])) is not None:
                        yield news
            now = await self.runs.get(run.key)
            if now is None or now.outcome is not None:
                break
            await asyncio.sleep(LOOK_S)  # its server is gone: another goes on with it
        if self._run is not None and self._run.key == run.key:
            self._run = None
        del self._added[run.key]
        async for news in self._came_of(now.outcome if now is not None else None, heard):
            yield news

    async def _came_of(self, outcome: str | None, heard: _Heard) -> AsyncIterator[News]:
        if outcome == "waiting" and (waits := await self._waits()):
            yield News("waits", waiting=asked_of(waits[0]))
        elif outcome == "finished" and heard.answer:
            yield News("answer", heard.answer)
        elif outcome == "cancelled":
            yield News("stopped")
        else:
            yield News("failed", heard.failed)
        for id, text in heard.unread.items() if outcome in ("finished", "waiting") else ():
            try:
                await self.starts.chats.queues.drop_unread(self.thread, id)
            except NotFoundError:  # asked or dropped already on their screen
                continue
            yield News("unread", text)

    async def ask(self, question: str, *, interrupted: str | None = None) -> None:
        with told_to_the_call():
            text = checked_text(question, self.app.state.config.max_question_chars)
            person = await self._person()
            await self.app.state.pace.ask(person)
            await self.starts.chats.refuse_deleted(person, self.thread_id)
            if await self.keystone.model_down(self.agent):
                raise no_model()
            asked = UserMessage(id=uuid.uuid4().hex, role="user", content=text)
            try:
                await self._start(person, asked, props={INTERRUPTED: interrupted})
            except RunBusyError:  # begun on their screen just now
                await self.starts.chats.queues.add(self.thread, text, agent=self.agent, thread_id=self.thread_id,
                                                   principal=person, incognito=self.incognito)

    async def add(self, text: str) -> bool:
        with told_to_the_call():
            person = await self._person()
            await self.app.state.pace.ask(person)
            if STEERING not in features_on(self.keystone, self.app.state.config, person):
                return False
            text = checked_text(text, self.app.state.config.max_question_chars)
            if self._run is not None:
                self._added.setdefault(self._run.key, []).append(text)
            return await self.reach.steer(self.thread, text)

    async def stop(self) -> None:
        running = await self.runs.running(self.thread)
        if running is not None:
            await self.reach.cancel(running.key)
        elif await self._waits():
            await stop_waiting(self.keystone, self.agent, self.thread)
        self._run = None

    async def settle(self, waiting: Waiting, answer: str | bool) -> bool:
        with told_to_the_call():
            person = await self._person()
            there = next((found for found in await self._waits() if found["id"] == waiting.id), None)
            if there is None or await self.runs.running(self.thread) is not None:
                return False
            await self._start(person, resume=[ResumeEntry(interrupt_id=waiting.id, status="resolved",
                                                          payload=payload_of(there, answer))])
            return True

    async def _start(self, person: Principal, *messages: UserMessage, props: dict[str, Any] | None = None,
                     resume: list[ResumeEntry] | None = None) -> None:
        self._run = await self.starts.asked(self.agent, person, run_input(
            self.thread_id, f"call-{uuid.uuid4().hex}", *messages, resume=resume,
            props={SPOKEN: True, IN_PARTS: self.in_parts, "incognito": self.incognito, **(props or {})}))
        self._begun.set()

    async def _waits(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = (await public_chat(self.keystone, self.agent, self.thread))["waiting"]
        return found

    async def _person(self) -> Principal:
        """The person as the project's sign-in knows them now, while they may talk with the agents. One whose sign-in
        can't be renewed goes on as they came: a call isn't long."""
        kept = kept_person(self.person)
        try:
            person: Principal | None = self.person
            if self.person.token is None or hasattr(self.starts.provider, "again"):
                person = await self.starts.person(kept)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            person = None
        if person is None or person.hashed_id() != self.person.hashed_id():
            self.signed_out.set()
            raise Refused(401, "auth.no_person", "nobody is signed in any more", fix="sign in, and call again")
        await self.keystone.refresh()
        require(self.app, CALLS, person)
        return person
