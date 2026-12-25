"""What a person is told in a chat app: the answer of a run they asked for there, the files made, what it waits for,
and how it went wrong. It is told by whichever server ends the run."""

from __future__ import annotations

import asyncio
import hashlib
import re
from typing import TYPE_CHECKING, Any

from ag_ui.core import CustomEvent, EventType

from keystone.chat_apps import ChatApp, ChatApps, Link
from keystone.core.background import Background
from keystone.core.errors import KeystoneError
from keystone.core.principal import owner_of
from keystone.server.chat_apps.waiting import waiting_in
from keystone.server.run import Run, log
from keystone.voice import Voice

if TYPE_CHECKING:
    from keystone.agents import Keystone

ANSWER = "keystone.answer"
WORKING_S = 4.0
"""How often it is shown that an answer is being worked on: an app shows it for about five seconds."""
MOST_FILES = 10


def run_id_of(app: str, message: str, *, spoken: bool = False) -> str:
    """The run of a message: the same when the app delivers it again, so it is asked once."""
    return f"{app}-{'v' if spoken else 't'}{hashlib.sha256(message.encode()).hexdigest()[:16]}"


class Telling:
    def __init__(self, keystone: Keystone, chat_apps: ChatApps) -> None:
        self.keystone, self.chat_apps, self.words = keystone, chat_apps, chat_apps.config.words
        self.beside = Background()
        """What is told beside the answers."""

    async def stop(self) -> None:
        """What is being told is told to its end."""
        if not await self.beside.settled(within=WORKING_S * 2):
            await self.beside.cancel()

    async def working(self, app: ChatApp, account: str, run: Run) -> None:
        """Show that an answer is being worked on, for as long as it is."""
        while not run.done:
            try:
                await app.working(account)
            except KeystoneError as exc:
                log.info("that an answer is being worked on could not be shown: %s", exc)
            async with run.changed:
                try:
                    await asyncio.wait_for(run.changed.wait_for(lambda: run.done), WORKING_S)
                except TimeoutError:
                    continue

    def asked_there(self, run: Run) -> tuple[str, bool] | None:
        """The chat app a run was asked in and whether it was spoken; None for a run that was asked elsewhere."""
        found = re.fullmatch(r"(.+)-([vt])[0-9a-f]{16}", run.key[1])
        return (found[1], found[2] == "v") if found and found[1] in self.chat_apps.apps else None

    async def whom(self, run: Run, name: str) -> Link | None:
        owner = owner_of(run.key[0])
        links = await (await self.chat_apps.store()).links(owner) if owner else []
        return next((link for link in links if link.app == name), None)

    async def ended(self, run: Run, link: Link, *, spoken: bool) -> None:
        app, account, words = self.chat_apps.app(link.app), link.account, self.words
        said = [e.value["data"] for e in run.events if isinstance(e, CustomEvent) and e.name == ANSWER]
        answer = said[-1] if said else None
        if run.outcome == "waiting":
            await self.waits(app, account, run.key[0], run.agent)
        elif run.outcome == "finished" and answer is not None:
            await app.send(account, answer["text"])
            await self._files(app, account, run.key[0], answer)
            if spoken and self.chat_apps.config.speak:
                await self._aloud(app, account, answer["text"])
        elif run.outcome != "finished":
            last = next((e for e in reversed(run.events) if e.type == EventType.RUN_ERROR), None)
            if getattr(last, "code", None) != "run.cancelled":  # they stopped it and know
                await app.send(account, words.failed.format(reason=getattr(last, "message", "")))
        for letter in run.unread if run.outcome != "finished" else ():
            await app.send(account, words.unread.format(text=letter.text))

    async def _files(self, app: ChatApp, account: str, thread: str, answer: dict[str, Any]) -> None:
        made = [(a, f) for a in (answer.get("data") or {}).get("artifacts") or [] for f in a.get("files") or []]
        for artifact, file in made[:MOST_FILES]:
            name = file["name"] if isinstance(file, dict) else str(file)
            path = self.keystone.artifacts.store.file(thread, artifact["id"], name)
            if not await app.send_file(account, path, artifact["title"]):
                await app.send(account, self.words.file_there.format(title=artifact["title"]))

    async def _aloud(self, app: ChatApp, account: str, answer: str) -> None:
        """The opening of the answer as a voice message. The text is there already: without a voice for its language
        nothing is missing."""
        voice: Voice | None = self.keystone.services.get("voice")
        if not voice or not voice.can_speak:
            return
        language = voice.language(answer)
        try:
            words = voice.words(answer, short=True, language=language)
            sound = b"".join([part async for part in voice.read(words, language=language, format="opus")])
            await app.send_voice(account, sound)
        except KeystoneError as exc:
            log.info("an answer was not read aloud: %s", exc)

    async def waits(self, app: ChatApp, account: str, thread: str, agent: str) -> None:
        """Ask the first thing the chat waits for; the next one is asked once this is answered."""
        if waiting := await waiting_in(self.keystone, agent, thread, self.chat_apps.config):
            await app.send(account, *waiting[0].shown())
