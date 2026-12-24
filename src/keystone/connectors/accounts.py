"""Each person's own accounts: connecting one, what opens it, renewing that, and letting it go."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import timedelta
from typing import Any, TypeVar

from keystone.connectors import oauth
from keystone.connectors.config import ConnectorsConfig
from keystone.connectors.protocols import TO_SEAL, Access, Connector, Fields, OAuth
from keystone.connectors.sealing import Sealer
from keystone.core.connectors import Connection, ConnectorError, ExpiredError, Offer, SignIn, SignInAgainError
from keystone.core.errors import NotFoundError, existing
from keystone.core.hashing import new_id, secret_hash
from keystone.core.results import utcnow
from keystone.storage import ConnectionStore

log = logging.getLogger(__name__)
SIGN_IN_FOR = timedelta(minutes=10)
T = TypeVar("T")
Store = Callable[[], Awaitable[ConnectionStore]]


class Accounts:
    """`store`: gives where they are kept, open. Owners are people's hashed ids."""

    def __init__(self, config: ConnectorsConfig, providers: Mapping[str, Connector], store: Store) -> None:
        self.config, self.providers, self.store = config, providers, store
        self.sealer = Sealer(config.keys)

    def provider(self, name: str) -> Connector:
        if name not in self.providers:
            raise NotFoundError(f"no provider '{name}' here")
        return self.providers[name]

    async def all(self, owner: str) -> list[Connection]:
        return [c for c in await (await self.store()).all(owner) if c.provider in self.providers]

    async def get(self, owner: str, id: str) -> Connection:
        found = await (await self.store()).get(owner, id)
        if found is None or found.provider not in self.providers:
            raise NotFoundError(f"no connection '{id}'")
        return found

    async def begin(self, owner: str, provider: str, connection: str | None = None) -> str:
        """Where to send the person to sign in. `connection`: the one that is connected again."""
        connector = self._with_page(provider)
        if self.config.redirect_url is None:
            raise ConnectorError("connectors.redirect_url is not set, so a sign-in can't come back",
                                 fix="set it to the page of your app that is registered with the provider")
        if connection is not None and (await self.get(owner, connection)).provider != provider:
            raise ConnectorError(f"that connection is not one of {provider}")
        page = await connector.page(self.config.redirect_url)
        address, begun = oauth.begin(page, self.config.redirect_url)
        if page is not connector.sign_in:
            begun = begun.model_copy(update={"page": page})
        key = secret_hash(begun.state)  # the table holds no `state` that could be used
        await (await self.store()).begin(SignIn(
            key=key, owner=owner, provider=provider, connection=connection, expires_at=utcnow() + SIGN_IN_FOR,
            sealed=self.sealer.seal(begun.model_dump_json(context=TO_SEAL), f"sign-in {owner} {key}")))
        return address

    async def finish(self, owner: str, answer: Mapping[str, str]) -> Connection:
        """The person is back with the provider's answer: its `state` and `code`, and `iss` when there is one."""
        key = secret_hash(answer.get("state", ""))
        found = await (await self.store()).finish(owner, key)
        if found is None:
            raise ConnectorError("this sign-in was not begun by you, was used already or has run out",
                                 fix="begin again")
        connector = self._with_page(found.provider)
        begun = oauth.Begun.model_validate_json(self.sealer.open(found.sealed, f"sign-in {owner} {key}"))
        access, offers = await oauth.finish(_page(connector, begun.page), begun, answer, connector.transport)
        return await self._connected(owner, found.provider, access, tuple(o for o in offers if o in connector.offers),
                                     found.connection)

    async def connect(self, owner: str, provider: str, fields: Mapping[str, str], connection: str | None = None
                      ) -> Connection:
        """Connect with what the person typed, once it has been tried."""
        connector = self.provider(provider)
        if not isinstance(connector.sign_in, Fields):
            raise ConnectorError(f"{provider} is connected at its own sign-in page", fix="send no fields")
        wanted = set(connector.sign_in.fields)
        if set(fields) != wanted or not all(fields.values()):
            raise ConnectorError(f"{provider} needs {', '.join(sorted(wanted))}, and nothing else")
        return await self._connected(owner, provider, Access(fields=dict(fields)), connector.offers, connection)

    def _with_page(self, provider: str) -> Connector:
        connector = self.provider(provider)
        if isinstance(connector.sign_in, Fields):
            raise ConnectorError(f"{provider} is connected with {', '.join(connector.sign_in.fields)}",
                                 fix="send them as fields")
        return connector

    async def _connected(self, owner: str, provider: str, access: Access, offers: tuple[Offer, ...],
                         again: str | None) -> Connection:
        """Kept: anew, or in place of the connection of the same account, or of the one that is connected again. Under
        another account it is another generation: what was written for the last one is not sent from this one."""
        try:
            account = await self.provider(provider).account(access)
        except ExpiredError as exc:
            raise SignInAgainError("the account doesn't let us in", fix="check the sign-in and try again") from exc

        def placing(there: list[Connection]) -> Connection:
            ours = [c for c in there if c.provider == provider]
            found = next((c for c in ours if c.account.casefold() == account.casefold()),
                         next((c for c in ours if c.id == again), None))
            if found is None:
                if len(there) >= self.config.most:
                    raise ConnectorError(f"you have {len(there)} accounts connected, which is the most",
                                         fix="disconnect one first")
                found = Connection(id=new_id(), owner=owner, provider=provider, account=account,
                                   offers=offers, sealed="")
            changed = {"account": account, "offers": offers, "sign_in_again": None,
                       "generation": found.generation + (found.account.casefold() != account.casefold())}
            return self._with(found.model_copy(update=changed), access)

        return await (await self.store()).place(owner, placing)

    def _with(self, connection: Connection, access: Access) -> Connection:
        sealed = self.sealer.seal(access.model_dump_json(context=TO_SEAL), _purpose(connection))
        return connection.model_copy(update={"sealed": sealed, "expires_at": access.expires_at, "updated_at": utcnow()})

    def _opened(self, connection: Connection) -> Access:
        return Access.model_validate_json(self.sealer.open(connection.sealed, _purpose(connection)))

    async def access(self, connection: Connection, refused: str | None = None) -> Access:
        """What opens the account now, renewed when it is about to run out, or when the provider `refused` that token.
        One server renews at a time: the next finds what the first was given."""
        _usable(connection)
        access = self._opened(connection)
        connector = self.provider(connection.provider)
        if isinstance(connector.sign_in, Fields) or not (oauth.stale(access) or access.token == refused):
            return access
        async with (await self.store()).held(connection.owner, connection.id) as held:
            now = existing(held.connection, f"connection '{connection.id}'")
            _usable(now)
            access = self._opened(now)
            if not (oauth.stale(access) or access.token == refused):
                return access
            try:
                access = await oauth.renewed(_page(connector, access.page), access, connector.transport)
            except SignInAgainError as exc:
                held.put(_shut(now, exc.message))
                lost = exc
            else:
                held.put(self._with(now, access))
                return access
        log.warning("connection %s has to be connected again", connection.id)
        raise lost

    async def reading(self, connection: Connection, read: Callable[[Access], Awaitable[T]]) -> T:
        """Read with it. A token that isn't taken is renewed once; when that doesn't help, only its person can."""
        access = await self.access(connection)
        for last in (False, True):
            try:
                return await read(access)
            except ExpiredError:
                renewed = access if last else await self.access(connection, refused=access.token)
                if renewed == access:  # nothing to renew, or it was renewed already
                    break
                access = renewed
        await self.shut_out(connection, access)
        raise SignInAgainError(f"{connection.account} doesn't let us in any more", fix="connect the account again")

    async def shut_out(self, connection: Connection, access: Access) -> None:
        """The account didn't take `access`: its person is asked to connect it again, unless they just did."""
        async with (await self.store()).held(connection.owner, connection.id) as held:
            if held.connection is not None and self._opened(held.connection) == access:
                held.put(_shut(held.connection, "the account doesn't let us in"))

    async def disconnect(self, owner: str, id: str) -> bool:
        """Forget what opens it, then tell the provider. False when the provider wasn't told: the person can take the
        access back there."""
        gone = existing(await (await self.store()).delete(owner, id), f"connection '{id}'")
        connector = self.providers.get(gone.provider)
        if connector is None or isinstance(connector.sign_in, Fields):
            return False
        try:
            access = self._opened(gone)
            return await oauth.revoke(_page(connector, access.page), access, connector.transport)
        except ConnectorError:
            return False

    async def rotate(self) -> int:
        """Seal everything anew with the first key. When it is done, the other keys can go. How many were left as they
        are, because none of the keys opens them."""
        store, left = await self.store(), 0
        for owner, id in await store.everyones():
            async with store.held(owner, id) as held:
                if held.connection is None:
                    continue
                try:
                    held.put(self._with(held.connection, self._opened(held.connection)))
                except ConnectorError:
                    left += 1
                    log.warning("connection %s can't be sealed anew: no key opens it", id)
        return left


def _page(connector: Connector, found: OAuth | None) -> OAuth:
    """The sign-in page an account was opened at: the one that was looked up then, or the connector's only one."""
    if found is None and isinstance(connector.sign_in, OAuth):
        return connector.sign_in
    if found is None:
        raise SignInAgainError("where this account was signed in is not known", fix="connect the account again")
    return found


def _purpose(connection: Connection) -> str:
    return f"connection {connection.owner} {connection.id}"


def _shut(connection: Connection, why: str) -> Connection:
    return connection.model_copy(update={"sign_in_again": why, "updated_at": utcnow()})


def _usable(connection: Connection) -> None:
    if connection.sign_in_again:
        raise SignInAgainError(f"{connection.account} has to be connected again: {connection.sign_in_again}",
                               fix="connect the account again")


def shown(connection: Connection) -> dict[str, Any]:
    """The connection as its person sees it."""
    return connection.model_dump(mode="json", exclude={"owner", "sealed", "expires_at", "generation"})
