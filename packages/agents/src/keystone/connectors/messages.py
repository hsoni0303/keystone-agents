"""A mail as it travels (RFC 5322 and MIME), read and written: one reader and one writer for every provider."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import EmailPolicy, default
from email.utils import format_datetime, make_msgid
from html.parser import HTMLParser
from typing import Any

from keystone.connectors.protocols import File
from keystone.core.connectors import Mail, MailContent, Person
from keystone.core.results import utcnow

BREAKS = frozenset({"p", "div", "br", "tr", "li", "table", "ul", "ol", "blockquote", "h1", "h2", "h3", "h4", "hr"})
UNSEEN = frozenset({"script", "style", "head", "title", "template"})
VOID = frozenset({"br", "hr", "img", "input", "meta", "link", "col", "area", "base", "embed", "source", "wbr"})
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])|mso-hide\s*:\s*all", re.I)
_ID = re.compile(r"<[^<>\s]+>")
_KIND = re.compile(rb"^content-type:", re.I | re.M)
PREVIEW_CHARS = 200


class _Sent(EmailPolicy):
    """Ids of other mails as they are: the library writes a long one as encoded words, which no program knows again."""

    def fold_binary(self, name: str, value: str) -> bytes:
        if name not in ("In-Reply-To", "References"):
            return super().fold_binary(name, value)
        return f"{name}: {f'{self.linesep} '.join(value.split())}{self.linesep}".encode("ascii", "replace")


class _Words(HTMLParser):
    """The words of a mail written in HTML that a reader would see."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.words: list[str] = []
        self._hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in BREAKS:
            self.words.append("\n")
        said = dict(attrs)
        if tag not in VOID and (self._hidden or tag in UNSEEN or "hidden" in said
                                or _HIDDEN.search(said.get("style") or "")):
            self._hidden.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self._hidden:  # an element left open ends with the one around it
            while self._hidden.pop() != tag:
                pass
        if tag in BREAKS:
            self.words.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.words.append(re.sub(r"\s+", " ", data))


def words_of(html: str) -> str:
    reader = _Words()
    reader.feed(html)
    reader.close()
    return tidy("".join(reader.words))


def tidy(text: str) -> str:
    lines = (" ".join(line.split()) for line in text.replace("\r\n", "\n").split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def preview_of(text: str) -> str:
    return " ".join(text.split())[:PREVIEW_CHARS]


def _header(message: Any, name: str) -> Any:
    """A header, or None when it is missing or too broken to read: senders write what they like."""
    try:
        raw = next((value for key, value in message.raw_items() if key.casefold() == name), None)
        return None if raw is None else default.header_factory(name, _said(raw))
    except Exception:
        return None


def _said(raw: str) -> str:
    """Letters that a sender put into a header as they are, which the library leaves as undecoded bytes."""
    return "".join(raw.splitlines()).encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _parsed(raw: bytes) -> Any:
    try:
        return message_from_bytes(raw, policy=default)
    except (ValueError, IndexError):  # the library can't read what kind a part is: then all of it is text
        return message_from_bytes(_KIND.sub(b"X-Content-Type:", raw), policy=default)


def _people(message: Any, name: str) -> list[Person]:
    """The addresses are those the header's own grammar says, taken before names are decoded: a name that reads like
    an address is only a name."""
    header = _header(message, name)
    found = [(a.display_name, a.addr_spec) for a in getattr(header, "addresses", ())]
    return [Person(address=address, name=re.sub(r"[<>\s]+", " ", name).strip()) for name, address in found
            if "@" in address]


def people_in(header: str) -> list[Person]:
    """The people of an address header on its own."""
    return _people(message_from_bytes(f"To: {' '.join(header.split())}\r\n\r\n".encode(), policy=default), "to")


def _text(message: Any) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = str(part.get_content())
    except (LookupError, ValueError, UnicodeError):  # a character set nobody knows
        content = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    return words_of(content) if part.get_content_subtype() == "html" else content.replace("\r\n", "\n").strip()


def read_message(raw: bytes, id: str, *, at: datetime | None = None, thread: str | None = None, cut: bool = False,
                 unread: bool = False) -> Mail:
    """`at`: when it arrived, as the mailbox says; the date a mail names is its sender's word."""
    message = _parsed(raw)
    body = _text(message)
    names = [part.get_filename() for part in message.walk()]
    return Mail(id=id, sender=next(iter(_people(message, "from")), Person(address="")), to=_people(message, "to"),
                cc=_people(message, "cc"), reply_to=_people(message, "reply-to"),
                subject=" ".join(str(_header(message, "subject") or "").split()), body=body, preview=preview_of(body),
                at=at or _date(message), attachments=[" ".join(_said(n).split()) for n in names if n],
                unread=unread, cut=cut,
                message_id=next(iter(_ID.findall(str(_header(message, "message-id") or ""))), ""),
                references=_ID.findall(str(_header(message, "references") or "")), thread=thread)


def _date(message: Any) -> datetime | None:
    found = getattr(_header(message, "date"), "datetime", None)
    return found if found is None or found.tzinfo else found.replace(tzinfo=UTC)


def write_message(account: str, mail: MailContent, files: Sequence[File]) -> bytes:
    """Plain text with its files, ready to go. The library that writes it refuses a line break in a header."""
    message = EmailMessage(policy=_Sent(linesep="\r\n"))
    message["From"] = account
    for name, people in (("To", mail.to), ("Cc", mail.cc)):
        if people:
            message[name] = ", ".join(people)
    message["Subject"] = " ".join(mail.subject.split())
    message["Date"] = format_datetime(utcnow())
    message["Message-ID"] = make_msgid(domain=account.rpartition("@")[2])
    if mail.answers is not None and mail.answers.message_id:
        message["In-Reply-To"] = mail.answers.message_id
        message["References"] = " ".join(dict.fromkeys((*mail.answers.references[-20:], mail.answers.message_id)))
    message.set_content(mail.body.rstrip() + "\n")
    for file in files:
        kind, _, detail = file.media_type.partition("/")
        message.add_attachment(file.data, maintype=kind or "application", subtype=detail or "octet-stream",
                               filename=file.name)
    return bytes(message)
