"""What a connector is: one class for one kind of account. It says how a person signs in, and offers mail, a calendar
or both. Everything else is done around it: keeping and renewing what opens the account, whose it is, what an agent
may do, and that a draft goes out once.

Reads raise `ConnectorError` when they fail. `SignInAgainError` means the account lets us in no longer. A send that was
handed over and never answered raises `UnsureError`; every other error of a send says that nothing went out."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, SerializationInfo, field_serializer

from keystone.core.connectors import (
    Busy,
    Event,
    EventContent,
    Mail,
    MailContent,
    MailHead,
    Offer,
)
from keystone.core.plugins import Registry, registry

TO_SEAL = {"to": "seal"}
"""The context for `model_dump_json` of what is encrypted right after: secrets are written out."""


class OAuth(BaseModel):
    """Sign-in at the provider's own page: the authorization code flow with PKCE."""

    authorize_url: str
    token_url: str
    client_id: str
    client_secret: SecretStr | None = None
    revoke_url: str | None = None
    scopes: dict[Offer, tuple[str, ...]]
    """What each offer needs. A person who grants less gets the offers they granted."""
    base_scopes: tuple[str, ...] = ()
    """Asked for always, such as the account's own address."""
    issuer: str | None = None
    """Checked when the answer names one."""
    names_issuer: bool = False
    """Its answers always name the issuer (RFC 9207): one that doesn't is refused."""
    resource: str | None = None
    """What the token is for (RFC 8707), where one sign-in service serves several."""
    secret_in_header: bool = False
    """The client's secret goes in an `Authorization` header and not in the form."""
    extra: dict[str, str] = Field(default_factory=dict)
    """Further parameters of the sign-in page."""

    @field_serializer("client_secret", when_used="json")
    def _sealed(self, secret: SecretStr | None, info: SerializationInfo) -> str | None:
        """Written out only where all of it is encrypted right after."""
        if secret is None:
            return None
        return secret.get_secret_value() if info.context == TO_SEAL else str(secret)


class Discovered(BaseModel):
    """Sign-in at a page that the other side names when it is asked: `Connector.page` finds it, each time somebody
    signs in. What was found is kept with the account, since only there its tokens can be renewed."""


class Fields(BaseModel):
    """Sign-in with what the person types: the name of each field and what it is for."""

    fields: dict[str, str] = Field(default_factory=lambda: {
        "username": "the address or name you sign in with",
        "password": "an app password, where the provider has them"})


class Access(BaseModel):
    """What opens an account, opened for one call."""

    model_config = ConfigDict(frozen=True)

    token: str = Field(default="", repr=False)
    refresh: str | None = Field(default=None, repr=False)
    expires_at: datetime | None = None
    fields: dict[str, str] = Field(default_factory=dict, repr=False)
    page: OAuth | None = Field(default=None, repr=False)
    """Where it was given, if that was looked up (`Discovered`)."""

    def address(self, domain: str | None) -> str:
        """The address behind the name that was typed: `domain` makes one of a bare name."""
        name = self.fields["username"]
        return name if "@" in name or domain is None else f"{name}@{domain}"


class MailQuery(BaseModel):
    """What to look for. All that is given must hold; nothing given: the newest."""

    words: str = ""
    person: str = ""
    """An address or a name, among the senders (or the recipients, in what was sent)."""
    since: datetime | None = None
    until: datetime | None = None
    unread: bool = False
    sent: bool = False
    """Look in what the person sent."""
    limit: int = 10

    def covers(self, at: datetime) -> bool:
        return (self.since is None or at >= self.since) and (self.until is None or at < self.until)


class News(BaseModel):
    """What came since a mark."""

    mark: str
    mails: list[MailHead] = Field(default_factory=list)
    missed: bool = False
    """The mark was too old: what came between it and now isn't known."""


class File(BaseModel):
    """A file that goes with a mail, read."""

    name: str
    media_type: str
    data: bytes = Field(repr=False)


class Connector:
    """The class to derive a connector from. `offers`: what it can do; with `mail` it has the methods of `MailBox`, with
    `calendar` those of `Calendar`. `config` of `{impl: my.module:MyConnector, config: {...}}` goes to `__init__`."""

    offers: tuple[Offer, ...] = ()
    sign_in: OAuth | Fields | Discovered = Fields()
    sends: bool = True
    """False: people may only look. Nothing can be drafted for it."""
    transport: httpx.AsyncBaseTransport | None = None
    """What its HTTP calls go over; None: the network."""

    async def page(self, redirect_url: str) -> OAuth:
        """The sign-in page, for one person who comes back to `redirect_url`."""
        assert isinstance(self.sign_in, OAuth)
        return self.sign_in

    async def account(self, access: Access) -> str:
        """The account's own address, asked with fresh access: this is also how a sign-in is tried."""
        raise NotImplementedError


@runtime_checkable
class MailBox(Protocol):
    async def search(self, access: Access, query: MailQuery) -> list[MailHead]:
        """The newest first."""
        ...

    async def read(self, access: Access, id: str) -> Mail:
        """One mail, without marking it read. `NotFoundError` when there is none."""
        ...

    async def send(self, access: Access, account: str, mail: MailContent, files: Sequence[File]) -> str | None:
        """Send once. Something to tell the person of it, if there is: a `phrase`, for a project to say its way."""
        ...

    async def news(self, access: Access, mark: str | None) -> News:
        """What came to the inbox after `mark`. Without a mark: nothing yet, only where it stands now."""
        ...


@runtime_checkable
class Calendar(Protocol):
    async def events(self, access: Access, start: datetime, end: datetime) -> list[Event]:
        """What is in the calendar between two moments, repeats one by one, the first first."""
        ...

    async def busy(self, access: Access, account: str, people: Sequence[str], start: datetime, end: datetime
                   ) -> list[Busy]:
        """When each of these is not free: one `Busy` for each, `unknown` where it can't be read."""
        ...

    async def create(self, access: Access, account: str, event: EventContent, key: str) -> str | None:
        """Put it in the calendar once and invite its guests. `key`: names this event, the same for one draft."""
        ...


CONNECTORS: Registry[Any] = registry("connectors")
"""The kinds a project may name: a class or function called with the settings of the provider."""
