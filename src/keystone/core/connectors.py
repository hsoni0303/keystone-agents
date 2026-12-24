"""A person's connections to their own mailbox and calendar, what is read there, and the drafts that wait for them.

These are the records alone, for whoever writes a connector or a store. What a draft is held to is in
`keystone.connectors.sending`."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from typing import Annotated, Final, Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from keystone.core.errors import KeystoneError
from keystone.core.principal import Owned, Principal
from keystone.core.results import utcnow

Offer = Literal["mail", "calendar", "tools"]
"""What an account is good for. `tools`: those of an MCP server that wants to know who is asking."""
OFFERS: Final[tuple[Offer, ...]] = ("mail", "calendar", "tools")
DraftState = Literal["draft", "sending", "sent", "failed", "unknown", "discarded"]
WAITING: Final[tuple[DraftState, ...]] = ("draft", "sending", "failed", "unknown")
SENDING_FOR = timedelta(minutes=5)
"""After this long nobody is sending any more: the server that did has stopped, and whether it went out is not known."""
LONGEST_SUBJECT, LONGEST_BODY = 300, 50_000
_ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


class ConnectorError(KeystoneError):
    """Refused, or failed for certain: nothing was sent."""

    code = "connector.refused"


class SignInAgainError(ConnectorError):
    """The other side no longer lets us in; only the person can change that."""

    code = "connector.sign_in"


class ExpiredError(Exception):
    """The other side didn't take the token. It is renewed once and the call made again."""


class UnsureError(ConnectorError):
    """It was handed over and no answer came: it may have gone out."""

    code = "connector.unsure"


def address_of(text: str) -> str:
    """One mail address, bare: refused when it is anything else."""
    said = text.strip()
    if len(said) > 254 or not _ADDRESS.fullmatch(said):
        raise ConnectorError(f"'{said[:80]}' is not a mail address", fix="give it as name@example.org")
    return said


def mail_addresses(text: str) -> list[str]:
    return [m.group().rstrip(".") for m in _ADDRESS.finditer(text)]


def unique(addresses: Iterable[str]) -> tuple[str, ...]:
    """In order, each once whatever its capitals."""
    found: dict[str, str] = {}
    for address in addresses:
        found.setdefault(address.casefold(), address)
    return tuple(found.values())


class Connection(Owned):
    """One account a person connected."""

    provider: str
    account: str
    offers: tuple[Offer, ...]
    sealed: str = Field(repr=False)
    """What opens it, encrypted (`keystone.connectors.sealing`)."""
    generation: int = 1
    """Counts the accounts it has been: a draft written for one is never sent from another."""
    expires_at: datetime | None = None
    sign_in_again: str | None = None
    """Why its person has to connect it again."""
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class OwnAccounts(Protocol):
    """The service `connectors`, as whoever calls something in a person's name needs it."""

    async def as_person[T](self, person: Principal, provider: str, call: Callable[[str], Awaitable[T]]) -> T:
        """`call` with the token of the person's account there. It raises `ExpiredError` when the token isn't taken."""
        ...


class SignIn(BaseModel):
    """A sign-in that a person began at a provider and hasn't come back from."""

    model_config = ConfigDict(frozen=True)

    key: str
    """The hash of its `state`: who reads the table can't finish it."""
    owner: str
    provider: str
    sealed: str = Field(repr=False)
    connection: str | None = None
    expires_at: datetime


class Person(BaseModel):
    """Someone in a mail or at a meeting."""

    model_config = ConfigDict(frozen=True)

    address: str
    name: str = ""


class MailHead(BaseModel):
    """A mail as a list shows it."""

    id: str
    sender: Person
    to: list[Person] = Field(default_factory=list)
    cc: list[Person] = Field(default_factory=list)
    subject: str = ""
    preview: str = ""
    at: datetime | None = None
    unread: bool = False


class Mail(MailHead):
    body: str = ""
    reply_to: list[Person] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)
    message_id: str = ""
    references: list[str] = Field(default_factory=list)
    thread: str | None = None
    cut: bool = False
    """The body is longer than what was read."""


class Event(BaseModel):
    """Something in a calendar."""

    id: str
    title: str = ""
    start: AwareDatetime
    end: AwareDatetime
    all_day: bool = False
    place: str = ""
    note: str = ""
    organizer: str = ""
    guests: list[str] = Field(default_factory=list)
    busy: bool = True


class Busy(BaseModel):
    """When someone is not free. `unknown`: their calendar can't be read from here."""

    who: str
    times: list[tuple[datetime, datetime]] = Field(default_factory=list)
    unknown: bool = False


class Attached(BaseModel):
    """A file made in the chat, as it was when it was attached."""

    model_config = ConfigDict(frozen=True)

    artifact: str
    name: str
    media_type: str
    size: int
    sha256: str


class Answered(BaseModel):
    """The mail a draft answers."""

    model_config = ConfigDict(frozen=True)

    id: str
    subject: str = ""
    message_id: str = ""
    references: tuple[str, ...] = ()
    thread: str | None = None


class MailContent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["mail"] = "mail"
    to: tuple[str, ...] = ()
    cc: tuple[str, ...] = ()
    subject: str = Field(default="", max_length=LONGEST_SUBJECT)
    body: str = Field(default="", max_length=LONGEST_BODY)
    attachments: tuple[Attached, ...] = ()
    answers: Answered | None = None

    @property
    def people(self) -> tuple[str, ...]:
        return unique((*self.to, *self.cc))


class EventContent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["event"] = "event"
    title: str = Field(min_length=1, max_length=LONGEST_SUBJECT)
    start: AwareDatetime
    end: AwareDatetime
    timezone: str = "UTC"
    place: str = Field(default="", max_length=LONGEST_SUBJECT)
    note: str = Field(default="", max_length=LONGEST_BODY)
    guests: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _forwards(self) -> EventContent:
        if self.end <= self.start:
            raise ValueError("an event ends after it starts")
        return self

    @property
    def people(self) -> tuple[str, ...]:
        return unique(self.guests)


Content = Annotated[MailContent | EventContent, Field(discriminator="kind")]


def title_of(content: Content) -> str:
    return content.subject if isinstance(content, MailContent) else content.title


class Draft(Owned):
    connection: str
    generation: int
    account: str
    """The account it goes out from."""
    content: Content
    known: tuple[str, ...] = ()
    """The addresses it may go to: those the person named or picked, and those in the mail it answers."""
    state: DraftState = "draft"
    notes: tuple[str, ...] = ()
    """What its person should look at before it goes."""
    suggested: tuple[str, ...] = ()
    """Addresses an agent found and nobody named. They are in none of its fields until the person picks them."""
    outcome: str | None = None
    """What there is to say of how sending it went."""
    thread: str | None = None
    """The chat it was written in (its stored thread)."""
    run_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    changed_at: datetime = Field(default_factory=utcnow)
    claimed_at: datetime | None = None

    @property
    def digest(self) -> str:
        """Of all that goes out and from where. Sending names the one that was looked at."""
        seen = {"connection": self.connection, "generation": self.generation, "account": self.account,
                "content": self.content.model_dump(mode="json")}
        return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()

    @property
    def now(self) -> DraftState:
        """Its state, once nobody can still be sending it."""
        lost = self.state == "sending" and self.claimed_at is not None and utcnow() - self.claimed_at > SENDING_FOR
        return "unknown" if lost else self.state
