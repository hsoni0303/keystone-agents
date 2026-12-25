"""A mail and calendar server on this machine, for trying agents and connectors without anybody's real account: IMAP to
read, SMTP to send, CalDAV for the calendars, and mailboxes that are filled from code. Only as much of each as
`keystone.connectors` and a careful test need. Never for real mail: it is unprotected, and listens on this machine
only."""

from __future__ import annotations

import base64
import re
import socketserver
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import SMTP, default
from email.utils import make_msgid
from http.server import BaseHTTPRequestHandler
from typing import Any
from xml.sax.saxutils import escape

_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|(\S+)')
_LITERAL = re.compile(rb"\{(\d+)\+?\}\r?\n$")


@dataclass
class Letter:
    uid: int
    raw: bytes
    at: datetime
    seen: bool = False

    @property
    def message(self) -> Any:
        return message_from_bytes(self.raw, policy=default)

    def says(self, word: str) -> bool:
        body = self.message.get_body(preferencelist=("plain", "html"))
        text = f"{self.message['subject']} {self.message['from']} {body.get_content() if body else ''}"
        return word.casefold() in text.casefold()


@dataclass
class Account:
    password: str
    folders: dict[str, list[Letter]] = field(default_factory=lambda: {"INBOX": [], "Sent": []})
    validity: int = 1
    events: dict[str, str] = field(default_factory=dict)
    """The calendar: each entry, in iCalendar's own form, under its name."""

    def put(self, folder: str, raw: bytes, at: datetime | None = None, *, seen: bool = False) -> int:
        letters = self.folders[folder]
        uid = max((x.uid for x in letters), default=0) + 1
        letters.append(Letter(uid, raw, at or datetime.now(UTC), seen))
        return uid


class PostOffice:
    """`accounts`: each address and its password. What is sent to one of them arrives there; `sent` has everything that
    was taken for delivery. `refuses`: addresses the server won't deliver to. `drops`: the line goes dead once a mail
    was taken, before the answer. `invites`: the calendar server says that it writes to guests; who was invited is in
    `invited`."""

    def __init__(self, accounts: dict[str, str]) -> None:
        self.accounts = {address: Account(password) for address, password in accounts.items()}
        self.sent: list[tuple[str, list[str], Any]] = []
        self.refuses: set[str] = set()
        self.drops = False
        self.invites = True
        self.invited: list[str] = []
        self.imap = self.smtp = self.caldav = ""

    def deliver(self, to: str, sender: str, subject: str, body: str, *, at: datetime | None = None,
                html: str | None = None, **headers: str) -> str:
        """Put a mail into someone's inbox; its Message-ID. `headers`: with `_` for `-`, as `reply_to`."""
        message = EmailMessage(policy=SMTP)
        message["From"], message["To"], message["Subject"] = sender, headers.pop("to", to), subject
        message["Message-ID"] = make_msgid(domain="post.example")
        for name, value in headers.items():
            message[name.replace("_", "-")] = value
        message.set_content(body)
        if html is not None:
            message.add_alternative(html, subtype="html")
        self.accounts[to].put("INBOX", bytes(message), at)
        return str(message["Message-ID"])

    def take(self, sender: str, people: list[str], raw: bytes) -> None:
        self.sent.append((sender, people, message_from_bytes(raw, policy=default)))
        for person in people:
            if person in self.accounts:
                self.accounts[person].put("INBOX", raw)

    @contextmanager
    def open(self, first_port: int | None = None) -> Iterator[PostOffice]:
        """Listen, on ports of this machine that `imap`, `smtp` and `caldav` then name: free ones, or `first_port` and
        the two after it."""
        servers = [_Server(("127.0.0.1", 0 if first_port is None else first_port + n), kind, self)
                   for n, kind in enumerate((_Imap, _Smtp, _Dav))]
        for server in servers:
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.imap, self.smtp, dav = (f"127.0.0.1:{s.server_address[1]}" for s in servers)
        self.caldav = f"http://{dav}/dav/"
        try:
            yield self
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True

    def __init__(self, address: tuple[str, int], kind: Any, office: PostOffice) -> None:
        super().__init__(address, kind)
        self.office = office


class _Line(socketserver.StreamRequestHandler):
    server: _Server
    account: Account | None = None

    def say(self, text: str | bytes) -> None:
        self.wfile.write((text.encode() if isinstance(text, str) else text) + b"\r\n")

    def signs_in(self, name: str, password: str) -> bool:
        found = self.server.office.accounts.get(name)
        self.account = found if found is not None and found.password == password else None
        return self.account is not None


class _Imap(_Line):
    letters: Sequence[Letter] = ()

    def handle(self) -> None:
        self.say("* OK ready")
        while line := self.rfile.readline():
            literal = b""
            while found := _LITERAL.search(line):
                self.say("+ go on")
                literal = self.rfile.read(int(found.group(1)))
                line = line[:found.start()] + b'"' + b"literal" + b'"' + self.rfile.readline()
            tag, _, rest = line.decode().strip().partition(" ")
            words = [m[0].replace('\\"', '"').replace("\\\\", "\\") if m[1] == "" else m[1]
                     for m in _TOKEN.findall(rest)]
            command = words.pop(0).upper()
            if command == "UID":
                command = words.pop(0).upper()
            if command == "LOGOUT":
                self.say(f"* BYE\r\n{tag} OK bye")
                return
            done = getattr(self, f"do_{command.lower()}", None)
            if done is None or (self.account is None and command not in ("CAPABILITY", "AUTHENTICATE", "LOGIN")):
                self.say(f"{tag} BAD not now")
            else:
                self.say(f"{tag} {done(words, literal)}")

    def do_capability(self, words: list[str], literal: bytes) -> str:
        self.say("* CAPABILITY IMAP4rev1 AUTH=PLAIN")
        return "OK done"

    def do_authenticate(self, words: list[str], literal: bytes) -> str:
        self.say("+ ")
        _, name, password = base64.b64decode(self.rfile.readline()).decode().split("\0")
        return "OK welcome" if self.signs_in(name, password) else "NO [AUTHENTICATIONFAILED] not you"

    def do_list(self, words: list[str], literal: bytes) -> str:
        self.say('* LIST (\\HasNoChildren) "/" "INBOX"\r\n* LIST (\\HasNoChildren \\Sent) "/" "Sent"')
        return "OK done"

    def do_examine(self, words: list[str], literal: bytes) -> str:
        assert self.account is not None
        self.letters = self.account.folders[words[0]]
        self.say(f"* {len(self.letters)} EXISTS\r\n* OK [UIDVALIDITY {self.account.validity}] valid")
        return "OK [READ-ONLY]"

    def do_append(self, words: list[str], literal: bytes) -> str:
        assert self.account is not None
        self.account.put(words[0], literal, seen=True)
        return "OK done"

    def do_search(self, words: list[str], literal: bytes) -> str:
        found, asked = list(self.letters), iter(words)
        for key in asked:
            if key == "CHARSET":
                next(asked)
            elif key == "UNSEEN":
                found = [x for x in found if not x.seen]
            elif key == "UID":
                first = int(next(asked).partition(":")[0])
                last = max((x.uid for x in found), default=0)
                found = [x for x in found if x.uid >= min(first, last)]
            elif key in ("SINCE", "BEFORE"):
                day = datetime.strptime(next(asked), "%d-%b-%Y").date()
                found = [x for x in found if (x.at.date() >= day) == (key == "SINCE")]
            elif key in ("TEXT", "FROM", "TO"):
                word = next(asked)
                word = literal.decode() if word == "literal" and literal else word
                found = [x for x in found if (x.says(word) if key == "TEXT" else
                                              word.casefold() in str(x.message[key]).casefold())]
        self.say(f"* SEARCH {' '.join(str(x.uid) for x in found)}")
        return "OK done"

    def do_fetch(self, words: list[str], literal: bytes) -> str:
        wanted, most = set(map(int, words[0].split(","))), re.search(r"<0\.(\d+)>", " ".join(words))
        for number, letter in enumerate(self.letters, 1):
            if letter.uid in wanted:
                part = letter.raw[:int(most.group(1)) if most else None]
                self.say(f"* {number} FETCH (UID {letter.uid} FLAGS ({'\\Seen' if letter.seen else ''}) INTERNALDATE "
                         f'"{letter.at:%d-%b-%Y %H:%M:%S %z}" BODY[]<0> {{{len(part)}}}')
                self.wfile.write(part)
                self.say(")")
        return "OK done"


class _Smtp(_Line):
    def handle(self) -> None:
        self.say("220 ready")
        office, sender, people = self.server.office, "", list[str]()
        while line := self.rfile.readline().decode().strip():
            command = line.partition(" ")[0].upper()
            address = "".join(re.findall(r"<([^>]*)>", line))
            if command == "EHLO":
                self.say("250-post office\r\n250 AUTH PLAIN")
            elif command == "AUTH":
                _, name, password = base64.b64decode(line.split()[2]).decode().split("\0")
                self.say("235 welcome" if self.signs_in(name, password) else "535 not you")
            elif command == "QUIT":
                self.say("221 bye")
                return
            elif self.account is None:
                self.say("530 sign in first")
            elif command == "MAIL":
                sender, people = address, []
                self.say("250 ok")
            elif command == "RCPT" and address in office.refuses:
                self.say("550 no such mailbox")
            elif command == "RCPT":
                people.append(address)
                self.say("250 ok")
            elif command == "DATA":
                self.say("354 go on")
                lines = []
                while (part := self.rfile.readline()) != b".\r\n":
                    lines.append(part.removeprefix(b"."))
                office.take(sender, people, b"".join(lines))
                if office.drops:
                    return
                self.say("250 taken")
            else:
                self.say("502 not here")


class _Dav(BaseHTTPRequestHandler):
    """One calendar for each account. A query gives every entry, whatever time it names: who asks looks again."""

    server: _Server

    def log_message(self, format: str, *args: Any) -> None:
        """Nothing is written of what is asked."""

    def _account(self) -> Account | None:
        said = self.headers.get("Authorization", "").removeprefix("Basic ")
        name, _, password = base64.b64decode(said).decode().partition(":")
        found = self.server.office.accounts.get(name)
        return found if found is not None and found.password == password else None

    def _answer(self, status: int, body: str = "", **headers: str) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())

    def _entries(self, *entries: tuple[str, str]) -> None:
        said = "".join(f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{prop}</d:prop></d:propstat>"
                       f"</d:response>" for href, prop in entries)
        self._answer(207, '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                          f'xmlns:c="urn:ietf:params:xml:ns:caldav">{said}</d:multistatus>')

    def _handle(self) -> None:
        account = self._account()
        asked = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if account is None:
            self._answer(401)
        elif self.command == "OPTIONS":
            self._answer(200, DAV="1, calendar-access" + (", calendar-auto-schedule" * self.server.office.invites))
        elif self.command == "PUT":
            name = self.path.rpartition("/")[2]
            if name in account.events:
                self._answer(412)
                return
            account.events[name] = asked
            if self.server.office.invites:
                self.server.office.invited += re.findall(r"ATTENDEE[^:]*:mailto:(\S+)", asked.replace("\r\n ", ""))
            self._answer(201)
        elif self.command == "REPORT":
            self._entries(*((f"/dav/me/diary/{name}", f"<c:calendar-data>{escape(text)}</c:calendar-data>")
                            for name, text in account.events.items()))
        elif "current-user-principal" in asked:
            self._entries(("/dav/", "<d:current-user-principal><d:href>/dav/me/</d:href></d:current-user-principal>"))
        elif "calendar-home-set" in asked:
            self._entries(("/dav/me/", "<c:calendar-home-set><d:href>/dav/me/</d:href></c:calendar-home-set>"))
        else:
            self._entries(("/dav/me/", "<d:resourcetype><d:collection/></d:resourcetype>"), ("/dav/me/diary/", (
                "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>Diary</d:displayname>")))

    do_OPTIONS = do_PUT = do_PROPFIND = do_REPORT = _handle
