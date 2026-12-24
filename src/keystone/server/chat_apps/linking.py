"""Linking an account of a chat app to a person, and ending that. A code names the person; the account is linked only
once a button says so, for a code may have been slipped to them. The log has whose account came and went, by the
person's hashed id."""

from __future__ import annotations

from typing import Any

from keystone.chat_apps import ChatApps, Choice, Incoming, Link
from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal
from keystone.server.run import log

LINK = "link:"
"""What a button that links begins with: the code comes after it, or nothing to leave it."""


class Linking:
    def __init__(self, chat_apps: ChatApps) -> None:
        self.chat_apps, self.words = chat_apps, chat_apps.config.words

    async def offer(self, name: str, said: Incoming, code: str) -> None:
        """Say whose code it is, and ask whether to link."""
        app = self.chat_apps.app(name)
        if await self.chat_apps.blocked(name, said.account):
            await app.send(said.account, self.words.too_many)
        elif (kept := await self.chat_apps.whose(name, said.account, code)) is None:
            await app.send(said.account, self.words.wrong_code)
        else:
            await app.send(said.account, self.words.confirm.format(account=said.name, person=_called(kept)),
                           [Choice(self.words.link, LINK + code.upper()), Choice(self.words.leave_it, LINK)])

    async def pressed(self, name: str, said: Incoming, code: str) -> None:
        """Link the account, or leave it. The code in a press is checked like one that is sent: it can be made up."""
        app, before = self.chat_apps.app(name), await (await self.chat_apps.store()).link(name, said.account)
        if not code:
            note = told = self.words.left
        elif await self.chat_apps.blocked(name, said.account):
            note = told = self.words.too_many
        elif (link := await self.chat_apps.link(name, said.account, said.name, code)) is None:
            note, told = self.words.left, self.words.wrong_code
        else:
            note = told = self.words.linked.format(person=_called(link.person))
            if before is not None and before.owner != link.owner:
                log.info("an account of %s was unlinked from %s", name, before.owner)
            log.info("an account of %s was linked to %s", name, link.owner)
        await app.settle(said, note)
        await app.send(said.account, told)

    async def end(self, link: Link) -> None:
        """End the link, and say so in the app: whoever holds the account sees that it ended."""
        await (await self.chat_apps.store()).drop(link.app, link.owner)
        log.info("an account of %s was unlinked from %s", link.app, link.owner)
        try:
            await self.chat_apps.app(link.app).send(link.account, self.words.unlinked)
        except KeystoneError as exc:
            log.warning("an account could not be told that it is unlinked: %s", exc)


def _called(kept: dict[str, Any]) -> str:
    person = Principal.model_validate(kept["person"])
    return person.name or person.user_id
