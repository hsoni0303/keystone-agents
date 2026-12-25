"""Any mailbox that speaks IMAP, and SMTP for sending: one short session for each call, in a thread of its own.
Folders are opened to read only, so nothing an agent reads is marked as read."""

from __future__ import annotations

import asyncio
import imaplib
import re
import ssl
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Literal, TypeVar

from keystone.connectors.api import plain_words
from keystone.connectors.messages import read_message, write_message
from keystone.connectors.protocols import Access, Connector, File, MailQuery, News
from keystone.connectors.smtp import Smtp
from keystone.core.connectors import ConnectorError, ExpiredError, Mail, MailContent, MailHead, address_of
from keystone.core.errors import ConfigError, NotFoundError
from keystone.core.http import this_machine
from keystone.core.words import phrase

Security = Literal["tls", "starttls", "none"]
START_BYTES, MOST_NEWS = 20_000, 50
"""What is read of each mail for a list: its header and the start of its text."""
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
NO_COPY = phrase("It was sent; a copy could not be put into the sent folder.")
BUSY = ("UNAVAILABLE", "INUSE", "LIMIT", "SERVERBUG")
"""Why a server may turn away a sign-in that is right (RFC 5530)."""
_LISTED = re.compile(rb'\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.+)')
_ARRIVED = re.compile(rb'INTERNALDATE "([^"]+)"')
T = TypeVar("T")


def host_and_port(address: str, port: int, security: Security) -> tuple[str, int]:
    host, _, given = address.partition(":")
    if security == "none" and not this_machine(host):
        raise ConfigError(f"'{address}' would be sent passwords unprotected", fix="use security: tls or starttls")
    return host, int(given or port)


class Imap(Connector):
    """`imap` and `smtp`: each server as `host` or `host:port`; without `smtp` people only read. `sent`: the folder of
    sent mail, for a server that doesn't say which it is. `save_sent`: put a copy there; off for a server that does
    so itself. `domain`: what makes an address of a name people sign in with."""

    offers = ("mail",)

    def __init__(self, imap: str, smtp: str | None = None, *, security: Security = "tls",
                 smtp_security: Security = "tls", sent: str | None = None, save_sent: bool = True,
                 domain: str | None = None, max_bytes: int = 10_000_000, timeout: float = 30.0) -> None:
        self.server = host_and_port(imap, 993 if security == "tls" else 143, security)
        self.security, self.sent, self.save_sent, self.max_bytes = security, sent, save_sent, max_bytes
        self.timeout, self.domain, self.sends = timeout, domain, smtp is not None
        self.smtp = None if smtp is None else Smtp(
            host_and_port(smtp, 465 if smtp_security == "tls" else 587, smtp_security), smtp_security, timeout)

    async def account(self, access: Access) -> str:
        await self._session(access, lambda conn: None)
        if self.smtp is not None:
            await asyncio.to_thread(self.smtp.tried, access)
        return address_of(access.address(self.domain))

    async def search(self, access: Access, query: MailQuery) -> list[MailHead]:
        def found(conn: imaplib.IMAP4) -> list[MailHead]:
            box = _Box(conn, "sent" if query.sent else "in", self._folder(conn, query.sent))
            uids, heads = box.found(query), list[MailHead]()
            while uids and len(heads) < query.limit:  # days are all IMAP knows of time, so the rest is looked at here
                some, uids = uids[-query.limit:], uids[:-query.limit]
                heads += [h for h in reversed(box.heads(some)) if h.at is None or query.covers(h.at)]
            return heads[:query.limit]

        return await self._session(access, found)

    async def read(self, access: Access, id: str) -> Mail:
        where, validity, uid = _parts(id)

        def found(conn: imaplib.IMAP4) -> Mail:
            box = _Box(conn, where, self._folder(conn, where == "sent"))
            mails = box.mails([uid], self.max_bytes) if box.validity == validity else []
            if not mails:
                raise NotFoundError(f"no mail '{id}': it was moved or deleted")
            return mails[0]

        return await self._session(access, found)

    async def news(self, access: Access, mark: str | None) -> News:
        """The mark is the folder's UIDVALIDITY and the last UID that was seen."""
        def found(conn: imaplib.IMAP4) -> News:
            box = _Box(conn, "in", "INBOX")
            validity, last = map(int, mark.split("/")) if mark else (0, 0)
            if mark is None or validity != box.validity:
                return News(mark=f"{box.validity}/{max(box.uids('ALL'), default=0)}", missed=mark is not None)
            # `n:*` names the last mail even when it is older than n
            new = [uid for uid in box.uids("UID", f"{last + 1}:*") if uid > last][:MOST_NEWS]
            return News(mark=f"{validity}/{max(new, default=last)}", mails=box.heads(new) if new else [])

        return await self._session(access, found)

    async def send(self, access: Access, account: str, mail: MailContent, files: Sequence[File]) -> str | None:
        if self.smtp is None:
            raise ConnectorError("no smtp server is set for this mailbox")
        raw = write_message(account, mail, files)
        await asyncio.to_thread(self.smtp.send, access, account, mail.people, raw)
        if not self.save_sent:
            return None

        def kept(conn: imaplib.IMAP4) -> None:
            _said(conn.append(self._folder(conn, True), r"(\Seen)", "", raw))

        try:
            await self._session(access, kept)
        except (ConnectorError, ExpiredError):
            return NO_COPY
        return None

    def _folder(self, conn: imaplib.IMAP4, sent: bool) -> str:
        """The folder as the server writes it: the one it marks as that of sent mail (RFC 6154)."""
        if not sent:
            return "INBOX"
        if self.sent is not None:
            return _quoted(self.sent)
        for line in _said(conn.list()):
            entry = _LISTED.match(line) if isinstance(line, bytes) else None
            if entry and rb"\sent" in entry["flags"].lower().split():
                return entry["name"].decode("ascii", "replace")
        raise ConnectorError("the server doesn't say which folder holds sent mail", fix=(
            "name it under connectors.providers as `sent`"))

    async def _session(self, access: Access, work: Callable[[imaplib.IMAP4], T]) -> T:
        def run() -> T:
            with self._signed_in(access) as conn:
                return work(conn)

        try:
            return await asyncio.to_thread(run)
        except (OSError, imaplib.IMAP4.error) as exc:
            raise ConnectorError(f"the mail server can't be reached or used ({type(exc).__name__})",
                                 fix="try again later") from exc

    @contextmanager
    def _signed_in(self, access: Access) -> Iterator[imaplib.IMAP4]:
        host, port = self.server
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=self.timeout) \
            if self.security == "tls" else imaplib.IMAP4(host, port, self.timeout)
        try:
            if self.security == "starttls":
                conn.starttls(ssl.create_default_context())
            _sign_in(conn, access.fields["username"], access.fields["password"])
            yield conn
        finally:
            with suppress(OSError, imaplib.IMAP4.error):
                conn.logout()


def _sign_in(conn: imaplib.IMAP4, name: str, password: str) -> None:
    try:
        if "AUTH=PLAIN" in conn.capabilities:  # any character, which LOGIN can't
            conn.authenticate("PLAIN", lambda _: f"\0{name}\0{password}".encode())
        else:
            conn.login(name, password)
    except imaplib.IMAP4.abort:
        raise
    except (imaplib.IMAP4.error, UnicodeEncodeError) as exc:
        if any(f"[{why}]" in str(exc).upper() for why in BUSY):
            raise ConnectorError("the mail server lets nobody in at the moment", fix="try again later") from None
        raise ExpiredError from None  # what the server said may repeat what was typed


class _Box:
    """A folder, open to read only."""

    def __init__(self, conn: imaplib.IMAP4, where: str, name: str) -> None:
        self.conn, self.where = conn, where
        _said(conn.select(name, readonly=True))
        self.validity = int((conn.response("UIDVALIDITY")[1] or [b"0"])[0] or 0)

    def uids(self, *asked: str, literal: str | None = None) -> list[int]:
        if literal is not None:
            self.conn.literal = literal.encode()  # type: ignore[assignment]
        return sorted(int(uid) for line in _said(self.conn.uid("SEARCH", *asked)) if line for uid in line.split())

    def found(self, query: MailQuery) -> list[int]:
        """The UIDs, the oldest first. A search carries one word beyond ASCII at most, so each has one of its own."""
        who = "TO" if query.sent else "FROM"
        words = [("TEXT", w) for w in plain_words(query.words)] + [(who, w) for w in plain_words(query.person)]
        asked = [part for key, w in words if w.isascii() for part in (key, _quoted(w))]
        asked += ["SINCE", _day(query.since.date() - timedelta(days=1))] if query.since else []
        asked += ["BEFORE", _day(query.until.date() + timedelta(days=2))] if query.until else []
        asked += ["UNSEEN"] if query.unread else []
        found = set(self.uids(*(asked or ["ALL"])))
        for key, word in words:
            if not word.isascii():
                found &= set(self.uids("CHARSET", "UTF-8", key, literal=word))
        return sorted(found)

    def heads(self, uids: Sequence[int]) -> list[MailHead]:
        return [MailHead.model_validate(m.model_dump(include=set(MailHead.model_fields)))
                for m in self.mails(uids, START_BYTES)]

    def mails(self, uids: Sequence[int], most: int) -> list[Mail]:
        """The mails with these UIDs, the oldest first, each as far as `most` bytes."""
        parts = f"(UID FLAGS INTERNALDATE BODY.PEEK[]<0.{most}>)"
        said = _said(self.conn.uid("FETCH", ",".join(map(str, uids)), parts))
        found: dict[int, Mail] = {}
        for i, part in enumerate(said):
            if not isinstance(part, tuple):
                continue
            after = said[i + 1] if i + 1 < len(said) and isinstance(said[i + 1], bytes) else b""
            about, raw = part[0] + after, part[1]
            named = re.search(rb"UID (\d+)", about)
            if named is not None:
                uid = int(named.group(1))
                found[uid] = read_message(raw, f"{self.where}-{self.validity}-{uid}", at=_arrived(about),
                                          unread=rb"\Seen" not in about, cut=len(raw) >= most)
        return [found[uid] for uid in sorted(found)]


def _said(answer: tuple[str, list[Any]]) -> list[Any]:
    if answer[0] != "OK":
        raise ConnectorError("the mail server refused the request")
    return answer[1]


def _quoted(text: str) -> str:
    return '"' + re.sub(r'(["\\])', r"\\\1", text) + '"'


def _day(day: date) -> str:
    return f"{day.day}-{MONTHS[day.month - 1]}-{day.year}"


def _arrived(about: bytes) -> datetime | None:
    found = _ARRIVED.search(about)
    return parsedate_to_datetime(found.group(1).decode().strip().replace("-", " ", 2)) if found else None


def _parts(id: str) -> tuple[str, int, int]:
    found = re.fullmatch(r"(in|sent)-(\d+)-(\d+)", id)
    if found is None:
        raise NotFoundError(f"no mail '{id[:80]}'")
    return found.group(1), int(found.group(2)), int(found.group(3))
