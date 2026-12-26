"""The accounts and drafts of a Keystone's people. What people do takes the person who acts, from your sign-in; what
agents do is in `mailing` and `planning`."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any, TypeVar, cast

from keystone.connectors.accounts import Accounts
from keystone.connectors.config import ConnectorsConfig
from keystone.connectors.mailing import mail_tools
from keystone.connectors.outbox import Outbox
from keystone.connectors.planning import calendar_tools
from keystone.connectors.problems import NO_KEYS
from keystone.connectors.protocols import Access, Calendar, Connector
from keystone.connectors.providers import built, mcp_accounts
from keystone.connectors.watching import MailTrigger, watch_tool
from keystone.core.connectors import Connection, ConnectorError, Event, Offer, SignInAgainError
from keystone.core.errors import ConfigError, FeatureOffError
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.standing import NEEDS, TRIGGERS
from keystone.storage import (
    ConnectionsHere,
    ConnectionStore,
    DraftsHere,
    DraftStore,
    LastingConnections,
    LastingDrafts,
)
from keystone.storage.shared import StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone

T = TypeVar("T")


class Connectors:
    """`providers`: connectors made in Python, by name, beside those of the project's `connectors:` section."""

    def __init__(self, keystone: Keystone, config: ConnectorsConfig | Mapping[str, Any] | None = None, *,
                 providers: Mapping[str, Connector] | None = None, connections: ConnectionStore | None = None,
                 drafts: DraftStore | None = None) -> None:
        self.keystone = keystone
        self.config, _ = settings_of(ConnectorsConfig, "connectors", keystone.project, config)
        servers = mcp_accounts(keystone.mcp.servers, self.config.providers | dict(providers or {}))
        self.providers = {name: built(name, settings) for name, settings in self.config.providers.items()} | dict(
            providers or {}) | servers
        if self.providers and not self.config.keys and keystone.storage is not None and connections is None:
            raise ConfigError(f"connectors.keys is not set: {NO_KEYS[0]}", fix=NO_KEYS[1])
        store: StoreInUse[ConnectionStore] = StoreInUse(keystone, connections, ConnectionsHere, LastingConnections)
        self._drafts: StoreInUse[DraftStore] = StoreInUse(keystone, drafts, DraftsHere, LastingDrafts)
        self.accounts = Accounts(self.config, self.providers, store)
        self.outbox = Outbox(self.config, self.accounts, self._drafts, keystone.file, keystone.display)
        keystone.services["connectors"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.on_close.append(self.outbox.close)
        if len(self.providers) > len(servers):
            for tool in (*mail_tools(self), *calendar_tools(self), watch_tool(self)):
                keystone.builder.defined_tools.setdefault(tool.name, tool)
            keystone.builder.forget()
        keystone.services.setdefault(TRIGGERS, {})[MailTrigger.kind] = MailTrigger
        keystone.services.setdefault(NEEDS, {})["account"] = self.signed_in
        if (standing := keystone.services.get("standing")) is not None:
            standing.checks.setdefault("account", self.signed_in)
            standing.kinds.setdefault(MailTrigger.kind, MailTrigger)

    def offers(self, offer: Offer) -> bool:
        """Whether people can connect an account with that here."""
        return any(offer in p.offers for p in self.providers.values())

    async def connected(self, person: Principal, offer: Offer) -> list[Connection]:
        """The person's connections with that."""
        return [c for c in await self.accounts.all(person.hashed_id()) if offer in c.offers]

    async def as_person[R](self, person: Principal, provider: str, call: Callable[[str], Awaitable[R]]) -> R:
        """`call` with the token of the person's account at `provider`."""
        found = next((c for c in await self.accounts.all(person.hashed_id()) if c.provider == provider), None)
        if found is None:
            raise SignInAgainError(f"the person has connected no account with {provider}",
                                   fix="tell them: they connect one in the app, and then ask again")
        return await self.accounts.reading(found, lambda access: call(access.token))

    async def signed_in(self, person: Principal, provider: str) -> str | None:
        """What is wrong with the person's account there, or None (a check for `needs` of a standing agent)."""
        async def token(_: str) -> None: ...

        try:
            await self.as_person(person, provider, token)
        except SignInAgainError as exc:
            return exc.message
        return None

    async def offering(self, person: Principal, offer: Offer, account: str | None = None) -> list[Connection]:
        """The person's connections with that, or the one of `account`. Never none: it raises instead."""
        if not getattr(self.keystone.features, offer):
            raise FeatureOffError(f"{offer} is switched off here")
        found = await self.connected(person, offer)
        what = "mailbox" if offer == "mail" else "calendar"
        if not found:
            raise ConnectorError(f"the person has connected no {what}", fix="tell them: they connect one in the app")
        if account is not None:
            named = [c for c in found if c.account.casefold() == account.strip().casefold()]
            if not named:
                raise ConnectorError(f"no {what} '{account}' is connected",
                                     fix=f"there is {', '.join(c.account for c in found)}")
            return named[:1]
        return found

    async def reading(self, connection: Connection, read: Callable[[Connector, Access], Awaitable[T]]) -> T:
        """Read with a connection: `read` is given its connector and what opens it."""
        connector = self.accounts.provider(connection.provider)
        return await self.accounts.reading(connection, lambda access: read(connector, access))

    async def events(self, connections: Sequence[Connection], start: datetime, end: datetime
                     ) -> list[tuple[Connection, Event]]:
        """What is in these calendars between two moments, the first first."""
        found = [(c, e) for c in connections
                 for e in await self.reading(c, lambda it, access: cast(Calendar, it).events(access, start, end))]
        return sorted(found, key=lambda f: f[1].start)

    def can_send(self, connection: Connection) -> None:
        if not self.accounts.provider(connection.provider).sends:
            raise ConnectorError(f"{connection.account} is connected for reading only",
                                 fix="give the text in the answer")

    async def rotate(self) -> int:
        """After a new key was put first under `connectors.keys`: seal every connection anew. How many no key opens."""
        return await self.accounts.rotate()

    async def _chat_deleted(self, thread: str) -> None:
        await (await self._drafts()).leave_chat(thread)
