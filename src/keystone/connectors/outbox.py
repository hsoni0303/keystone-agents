"""Drafts of mails and events, and the one way out for them: their person sends the very draft they saw, once."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import ValidationError

from keystone.connectors.accounts import Accounts
from keystone.connectors.config import ConnectorsConfig
from keystone.connectors.protocols import Access, Calendar, File, MailBox
from keystone.connectors.sending import checked, claimed, discarded, edited, settled
from keystone.core.background import Background
from keystone.core.connectors import Attached, Connection, ConnectorError, Draft, ExpiredError, MailContent, UnsureError
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError, NotFoundError, existing
from keystone.core.principal import Principal
from keystone.core.results import utcnow
from keystone.core.tooling import problems_said
from keystone.core.words import phrase
from keystone.storage import DraftStore
from keystone.storage.shared import PAGE, Place

log = logging.getLogger(__name__)
HOUR = timedelta(hours=1)
UNSURE = phrase("{why}. Look in the account whether it went out.")
BROKE_OFF = phrase("it broke off ({why}). Look in the account whether it went out.")
NOT_LET_IN = phrase("the account didn't let us in; send it again")
SHUT_OUT = phrase("the account doesn't let us in any more: connect it again")
FileOf = Callable[[str, str, str], Path]
"""Where a file made in a chat is: (stored chat, artifact, name)."""


class Outbox:
    def __init__(self, config: ConnectorsConfig, accounts: Accounts, store: Callable[[], Awaitable[DraftStore]],
                 file: FileOf, display: Display = DEFAULT_DISPLAY) -> None:
        self.config, self.accounts, self.store, self.file, self.display = config, accounts, store, file, display
        self.sending = Background()

    async def get(self, person: Principal, id: str) -> Draft:
        return existing(await (await self.store()).get(person.hashed_id(), id), f"draft '{id}'")

    async def page(self, person: Principal, *, waiting: bool = True, limit: int = PAGE, after: Place | None = None
                   ) -> list[Draft]:
        return await (await self.store()).page(person.hashed_id(), waiting=waiting, limit=limit, after=after)

    async def add(self, draft: Draft) -> Draft:
        """An agent's draft. It goes nowhere."""
        checked(draft.content, self.config.sending)
        return await (await self.store()).add(draft)

    async def change(self, person: Principal, id: str, rule: Callable[[Draft], Draft]) -> Draft:
        return existing(await (await self.store()).change(person.hashed_id(), id, rule), f"draft '{id}'")

    async def edit(self, person: Principal, id: str, changes: dict[str, Any]) -> Draft:
        """As its person writes it anew. Changing nothing says that it is still right."""
        try:
            return await self.change(person, id, lambda draft: edited(draft, changes, self.config.sending))
        except ValidationError as exc:
            raise ConnectorError(f"it can't be saved: {problems_said(exc, 'it')}") from exc

    async def discard(self, person: Principal, id: str) -> Draft:
        return await self.change(person, id, discarded)

    def attached(self, thread: str, artifact: str, name: str, media_type: str) -> Attached:
        """A file as it is now. The digest of a draft covers it, so another file is another draft."""
        data = self.file(thread, artifact, name).read_bytes()
        return Attached(artifact=artifact, name=name, media_type=media_type, size=len(data),
                        sha256=hashlib.sha256(data).hexdigest())

    async def send(self, person: Principal, id: str, digest: str) -> Draft:
        """Send it, once. `digest`: of the draft they looked at. Whatever can fail without anything going out is done
        before it is taken for sending; from there on nobody sends it again unless it failed for certain."""
        limits = self.config.sending
        if person.channel not in self.config.send_from:
            raise ConnectorError(f"nothing is sent from {person.channel}", fix="send it from the app itself")
        draft = await self.get(person, id)
        claimed(draft, digest, limits, 0)
        connection = await self._connection(draft)
        files = await asyncio.to_thread(self._files, draft)
        access = await self.accounts.access(connection)
        store = await self.store()
        taken = existing(await store.claim(
            draft.owner, id, lambda now, lately: claimed(now, digest, limits, lately), since=utcnow() - HOUR),
            f"draft '{id}'")
        task = self.sending.start(self._sent(taken, connection, access, files))
        return await asyncio.shield(task)  # the person may close the page; what is on its way goes on

    async def close(self) -> None:
        """Wait for what is on its way, so that how it ended is still written down."""
        await self.sending.settled()

    async def _connection(self, draft: Draft) -> Connection:
        try:
            found = await self.accounts.get(draft.owner, draft.connection)
        except NotFoundError as exc:
            raise ConnectorError(f"{draft.account} is no longer connected", fix="connect it again, then ask for a new "
                                 "draft") from exc
        if found.generation != draft.generation:
            raise ConnectorError(f"it was written for {draft.account}, and that connection is now {found.account}",
                                 fix="ask for a new draft")
        return found

    def _files(self, draft: Draft) -> list[File]:
        attachments = draft.content.attachments if isinstance(draft.content, MailContent) else ()
        found = []
        for one in attachments:
            try:
                data = self.file(draft.thread or "", one.artifact, one.name).read_bytes()
            except (KeystoneError, OSError) as exc:
                raise ConnectorError(f"the file {one.name} is gone", fix="take it out of the draft") from exc
            if hashlib.sha256(data).hexdigest() != one.sha256:
                raise ConnectorError(f"the file {one.name} is not the one that was attached", fix=(
                    "take it out of the draft, or have it attached again"))
            found.append(File(name=one.name, media_type=one.media_type, data=data))
        return found

    async def _sent(self, draft: Draft, connection: Connection, access: Access, files: Sequence[File]) -> Draft:
        connector, content = self.accounts.provider(connection.provider), draft.content
        state: Literal["sent", "failed", "unknown"] = "sent"
        try:
            if isinstance(content, MailContent):
                said = await cast(MailBox, connector).send(access, connection.account, content, files)
            else:
                said = await cast(Calendar, connector).create(access, connection.account, content, draft.id)
            said = self.display.say(said) if said else None
        except UnsureError as exc:
            state, said = "unknown", self.display.say(UNSURE, why=exc.message)
        except ExpiredError:
            state, said = "failed", await self._let_in_again(connection, access)
        except ConnectorError as exc:
            state, said = "failed", exc.message
        except Exception as exc:  # a connector that breaks in the middle: nobody knows how far it came
            log.exception("sending draft %s", draft.id)
            state, said = "unknown", self.display.say(BROKE_OFF, why=type(exc).__name__)
        log.info("draft %s: %s", draft.id, state)
        ended = await (await self.store()).change(draft.owner, draft.id, lambda now: settled(now, state, said))
        return ended or settled(draft, state, said)

    async def _let_in_again(self, connection: Connection, access: Access) -> str:
        """The account took neither the access nor the draft. What can be renewed is, for the next time."""
        try:
            if await self.accounts.access(connection, refused=access.token) != access:
                return self.display.say(NOT_LET_IN)
            await self.accounts.shut_out(connection, access)
        except ConnectorError as exc:
            return exc.message
        return self.display.say(SHUT_OUT)
