"""Fetching the messages of chat apps that this server is not sent them by. Of several servers with one database, one at
a time reads an app; another goes on where it stopped."""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Sequence

from keystone.chat_apps import ChatApp, Incoming
from keystone.core.errors import KeystoneError
from keystone.server.chat_apps.talk import Talk
from keystone.server.run import log

HOLD_S = 90.0
"""How long a server has an app for itself: longer than one wait for messages."""
LONGEST_PAUSE_S = 60.0


class Reading:
    def __init__(self, talk: Talk) -> None:
        self.talk, self.chat_apps = talk, talk.chat_apps
        self.server = uuid.uuid4().hex

    async def watch(self) -> None:
        """Read every app until the server stops."""
        if self.chat_apps:
            try:
                await asyncio.gather(*(self._read(name, app) for name, app in self.chat_apps.apps.items()))
            finally:
                await self.talk.telling.stop()

    async def _read(self, name: str, app: ChatApp) -> None:
        opened, pause = False, 1.0
        while not self.talk.runs.stopping:
            try:
                if not opened:
                    await app.open()
                    opened = True
                if not app.polls:
                    return
                if not await self.look(name, app):
                    await asyncio.sleep(HOLD_S / 3)
                pause = 1.0
            except asyncio.CancelledError:
                await self._let_go(name)
                raise
            except Exception as exc:
                log.warning("the messages of %s could not be read: %s", name, exc,
                            exc_info=not isinstance(exc, KeystoneError))
                await asyncio.sleep(pause)
                pause = min(pause * 2, LONGEST_PAUSE_S)
        await self._let_go(name)

    async def look(self, name: str, app: ChatApp) -> bool:
        """Read once and do what was asked. False: another server reads this app."""
        store = await self.chat_apps.store()
        mine, position = await store.hold(name, self.server, HOLD_S)
        if not mine:
            return False
        found, now = await app.updates(position)
        if found:
            await store.hold(name, self.server, HOLD_S)
            await self.handled(name, found)
        if now is not None and now != position:
            await store.read_to(name, self.server, now)
        return True

    async def handled(self, name: str, found: Sequence[Incoming]) -> None:
        """Do what messages ask for: those of one account in their order, those of several at once."""
        by_account: dict[str, list[Incoming]] = defaultdict(list)
        for said in found:
            by_account[said.account].append(said)

        async def of_one(messages: list[Incoming]) -> None:
            for said in messages:
                await self.talk.handle(name, said)

        await asyncio.gather(*map(of_one, by_account.values()))

    async def _let_go(self, name: str) -> None:
        try:
            await (await self.chat_apps.store()).let_go(name, self.server)
        except KeystoneError as exc:
            log.info("another server reads %s a little later: %s", name, exc)
