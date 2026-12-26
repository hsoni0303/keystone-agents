"""The computers of a project: each person's own, started when an agent first needs it, stopped when nobody has used it
for a while, and never used by the agent while the person has it in hand."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import re
import shutil
import time
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import takewhile
from pathlib import Path
from typing import Any, Literal

from keystone.computer.config import ComputerConfig
from keystone.computer.machine import ComputerError, ComputerRefusedError, DockerMachine, Machine
from keystone.computer.net import Net, join, kept_word
from keystone.computer.ready import ReadyMachine, places
from keystone.computer.ssh import SshMachine
from keystone.core.addresses import host_of
from keystone.core.errors import KeystoneError
from keystone.core.plugins import build_impl
from keystone.core.principal import ANONYMOUS, Principal

log = logging.getLogger("keystone.computer")
LOOK_EVERY_S = 30.0
READ_S = 3.0
"""How long a terminal that can't be used says so."""
LEFT_ALONE_S = 60.0
"""A computer used or watched so lately is taken from nobody for somebody else."""
_MARKS = r"(?: \[[\w-]+(?:=[^\]\"\n]*)?\])*? \[ref={ref}\]"
"""What the browser says of an element, right after its name. Whatever stands further on is the page's own text, and a
page may write "[ref=e5]" there."""
_ROLE = r"^(?P<in> *)- '?(?P<role>[\w-]+)(?: \"(?P<name>(?:[^\"\\]|\\.)*)\")?" + _MARKS
_LINK = (r"^(?P<in> *)- '?link(?: \"(?:[^\"\\]|\\.)*\")?" + _MARKS + r"[^\n]*\n(?:(?P=in) +(?!- /url:)[^\n]*\n)*?"
         r"(?P=in) +- /url: (?P<to>[^\n]*)")
_PRESSED = re.compile(r" *- '?(?:(?:button|link|menuitem|option|tab|switch|checkbox|radio)\b|.*\[cursor=pointer\])")
_RUNS = re.compile(r"[\"']?\s*(?:javascript|data|vbscript|blob):", re.IGNORECASE)

Hand = Literal["agent", "person"]


@dataclass(frozen=True)
class Wanted:
    """A page that lets only a person in: which site, and the chat that goes on when they are through."""

    site: str
    thread: str | None
    since: datetime


@dataclass(eq=False)
class Computer:
    key: str
    machine: Machine
    net: Net | None
    owner: str
    """The hash of the person it belongs to."""
    hand: Hand = "agent"
    """Who works it now."""
    turns: int = 0
    """How often it has changed hands."""
    declined: int = 0
    """How often the person gave it to the agent without having taken it: they were asked to, and don't want to."""
    walls: dict[tuple[str | None, str], int] = field(default_factory=dict)
    """(chat, site): how often the person was asked to get through something there."""
    used: float = field(default_factory=time.monotonic)
    watched: float = 0.0
    """When its person last looked at the live screen."""
    shown: bool = False
    """The browser has been open there."""
    allowed: set[tuple[str, str]] = field(default_factory=set)
    """(chat, site): where the person let agents type and click."""
    desks: dict[str | None, Desk] = field(default_factory=dict)
    """Where each chat works on it."""
    tried: dict[str, int] = field(default_factory=dict)
    """How often an agent has worked on the captcha of a site."""
    wanted: dict[str | None, Wanted] = field(default_factory=dict)
    """The pages that wait for the person now, by chat."""
    questions: dict[str, str] = field(default_factory=dict)
    """What the person was asked, by the step that waits for their yes."""
    terminals: set[asyncio.Task[None]] = field(default_factory=set)
    """Those the person has open on the desktop."""
    on_hand: list[Callable[[Computer, Hand], Awaitable[None]]] = field(default_factory=list)
    """Called before it changes hands, with whom it goes to."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    running: bool = False
    asking: int = 0
    """How many requests are going on."""

    @property
    def shows(self) -> bool:
        """Whether there is something to see on its screen, which is empty until a page is open."""
        return self.running and (self.machine.desktop or self.shown)

    def desk(self, chat: str | None) -> Desk:
        return self.desks.setdefault(chat, Desk(self, chat))

    async def give(self, to: Hand, chat: str | None = None) -> None:
        """Put it into the hand of the person, with the page of that chat before them, or of the agent."""
        if to == self.hand:
            self.declined += to == "agent"
            return
        for told in self.on_hand if self.running else ():
            await told(self, to)
        if self.net is not None:
            self.net.by_person = to == "person"
        self.hand, self.turns = to, self.turns + 1
        self.tried.clear()
        for task in self.terminals if to == "agent" else ():
            task.cancel()
        if self.running:
            with contextlib.suppress(KeystoneError):  # a machine whose image is older knows nothing of it
                if to == "person" and (not self.shows or (chat in self.desks and self.desks[chat].url)):
                    await self.ask("show", for_person=True, who=chat or "")  # else they take over an empty screen
                await self.ask("handed", to=to, for_person=True)
        await asyncio.to_thread(self.machine.handed, to)

    async def terminal(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """The terminal of the desktop: a shell where commands run, while the person has the computer in hand."""
        if self.hand != "person":
            writer.write(b"Take the computer in hand to use the terminal.\r\n")
            await writer.drain()
            await asyncio.sleep(READ_S)
            return
        shell = await asyncio.create_subprocess_exec(
            *self.machine.on_it(["script", "--quiet", "--flush", "--return", "--command",
                                 "stty cols 100 rows 28; TERM=xterm exec bash", "/dev/null"], given=True),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        assert shell.stdin is not None
        assert shell.stdout is not None
        ways = asyncio.create_task(_first(join(reader, shell.stdin), join(shell.stdout, writer)))
        self.terminals.add(ways)
        try:
            await asyncio.wait([ways])
        finally:
            self.terminals.discard(ways)
            ways.cancel()
            with contextlib.suppress(ProcessLookupError):
                shell.kill()
            await shell.wait()

    async def ask(self, what: str, *, for_person: bool = False, **fields: Any) -> dict[str, Any]:
        """A request to it. Several chats may ask at once, each for its own page (`Desk.ask`)."""
        turns = self.turns
        if self.hand == "person" and not for_person:
            raise ComputerRefusedError("the person has the computer in hand now")
        self.used = time.monotonic()
        if self.net is not None:
            fields["way"] = self.net.word
        self.asking += 1
        try:
            found = await self.machine.ask(what, **fields)
        finally:
            self.asking -= 1
        if self.net is not None and found.get("url"):
            found["reached"] = self.net.reached(found["url"])
        self.shown = self.shown or what == "show" or str(found.get("url") or "").startswith(("http://", "https://"))
        if turns != self.turns and not for_person:
            raise ComputerRefusedError("the person took the computer in hand meanwhile. Look again when they have "
                                       "given it back")
        if "text" in found and self.hand == "agent" and not found.get("captcha"):  # it is through, or never met one
            self.tried.pop(host_of(found["url"] or ""), None)
        return found


@dataclass(eq=False)
class Desk:
    """The place of one chat on a computer: a page of its own in the browser, whose sign-ins and files all share."""

    computer: Computer
    chat: str | None
    page: str = ""
    """The page as an agent last read it: what a `ref` stands for."""
    url: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def ask(self, what: str, *, for_person: bool = False, **fields: Any) -> dict[str, Any]:
        """A request to its page. What an agent asks for is not done while the person has the computer in hand, and
        isn't told when they took it meanwhile: it would show what they do."""
        async with self.lock:
            found = await self.computer.ask(what, for_person=for_person, who=self.chat or "", **fields)
        self.url = str(found.get("url") or self.url)
        if "text" in found and self.computer.hand == "agent":  # what the person has open is kept nowhere
            self.page = found["text"]
        return found

    async def glance(self) -> bytes:
        """A picture of its page, for the person, whatever is in front."""
        return base64.b64decode((await self.computer.machine.ask("glance", who=self.chat or ""))["picture"])

    async def enter(self, ref: str, value: str, site: str) -> None:
        """Type what the person gave into a field of the page, if it is still the site they were asked about. The value
        is kept nowhere, and what an agent reads of the page shows dots in its place."""
        url = (await self.ask("where", for_person=True))["url"] or ""
        if not site or host_of(url) != site:
            raise ComputerRefusedError(f"the page is no longer on {site or 'that site'}: nothing was typed")
        await self.ask("secret", ref=ref, value=value, for_person=True)

    def element(self, ref: str | None) -> tuple[str, str]:
        """What a `ref` of the page is, and what it is called: ("button", "Book it")."""
        found = re.search(_ROLE.replace("{ref}", re.escape(ref or "-")), self.page, re.MULTILINE)
        return (found["role"], found["name"] or "") if found else ("", "")

    def around(self, ref: str | None) -> str:
        """All that a click on a `ref` may mean, in the page's words: what stands in it, and the button, link or other
        thing to click that it stands in. An icon in a button presses the button."""
        found = re.search(_ROLE.replace("{ref}", re.escape(ref or "-")), self.page, re.MULTILINE)
        if found is None:
            return ""
        depth, above = len(found["in"]), self.page[:found.start()].splitlines()
        first, *rest = self.page[found.start():].splitlines()
        said = [first, *takewhile(lambda line: len(line) - len(line.lstrip(" ")) > depth, rest)]
        for line in reversed(above):
            at = len(line) - len(line.lstrip(" "))
            if line.strip() and at < depth:
                depth = at
                said += [line] if _PRESSED.match(line) else []
        return "\n".join(said)

    def leads(self, ref: str | None) -> bool:
        """Whether a `ref` is a link to another page. Pages also make buttons of links that lead nowhere, or only to a
        place in the same page."""
        found = re.search(_LINK.replace("{ref}", re.escape(ref or "-")), self.page, re.MULTILINE)
        to = found["to"].strip("\"' ") if found is not None else ""
        return to != "" and not to.startswith("#") and not _RUNS.match(to)


async def _first(*ways: Coroutine[Any, Any, None]) -> None:
    """Until one of them ends; then none goes on."""
    tasks = [asyncio.create_task(way) for way in ways]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()


class Computers:
    def __init__(self, config: ComputerConfig, root: Path, blocked: Sequence[str] = ()) -> None:
        """`blocked`: sites that are closed to agents, but not to the person."""
        self.config, self.root, self.blocked = config, root, list(blocked)
        self.make: Callable[[str, Path], Machine] = self._machine
        self.on_hand: list[Callable[[Computer, Hand], Awaitable[None]]] = []
        """What each computer calls before it changes hands."""
        self.shared = False
        """The person's folder lies on each computer (`files`)."""
        self._all: dict[str, Computer] = {}
        self._watch: asyncio.Task[None] | None = None
        self._starting = asyncio.Lock()

    def _machine(self, key: str, net: Path) -> Machine:
        if self.config.machine == "docker":
            return DockerMachine(key, self.config, net)
        if self.config.machine == "ssh":
            return SshMachine(key, self.config, net)
        if self.config.machine == "ready":
            return ReadyMachine(key, self.config, net)
        made = build_impl(self.config.machine)
        if not isinstance(made, Machine):
            raise ComputerError(f"{self.config.machine.impl} is no Machine",
                                fix="make it a subclass of keystone.computer.Machine")
        return made

    def key(self, person: Principal, thread: str | None) -> str:
        """One for the person, or for the chat, of this project. Strangers never share one: each would find what the
        others signed in to."""
        if self.config.ssh.shared:
            whose = "everybody"
        elif self.config.per == "chat" or person.user_id == ANONYMOUS.user_id:
            whose = f"chat {thread}"
        else:
            whose = person.hashed_id()
        return hashlib.sha256(f"{self.config.name or self.root.resolve()}\n{whose}".encode()).hexdigest()[:20]

    def wanting(self, person: Principal) -> list[Wanted]:
        """The pages that wait for the person to take a computer of theirs."""
        return [w for c in self._all.values() if c.owner == person.hashed_id() for w in c.wanted.values()]

    def of(self, person: Principal, thread: str | None = None) -> Computer | None:
        """The person's computer, when there is one."""
        return self._all.get(self.key(person, thread))

    async def ready(self, person: Principal, thread: str | None) -> Computer:
        """The person's computer, running."""
        key = self.key(person, thread)
        if self.config.machine == "ssh" and not self.config.ssh.shared and person.user_id == ANONYMOUS.user_id:
            raise ComputerRefusedError("a server is one person's own, and nobody said who is asking")
        async with self._starting:
            found = self._all.get(key)
            if found is None:
                folder = (self.root / self.config.folder / key).resolve()
                machine = self.make(key, folder)
                net = Net(folder, self.config, self.blocked) if machine.through_us else None
                found = self._all[key] = Computer(key, machine, net, person.hashed_id(),
                                                       on_hand=self.on_hand)
                if net is not None and self.config.desktop:
                    net.terminal = found.terminal
            await self._room(found)
            self._watch = self._watch or asyncio.create_task(self._keep_watch())
        async with found.lock:
            standing = isinstance(found.machine, ReadyMachine)
            if found.net is not None and not found.machine.linked and not standing:
                await found.net.open()
            await asyncio.to_thread(found.machine.start)
            if found.net is not None and isinstance(found.machine, ReadyMachine):
                await found.net.open(found.machine.net)  # which one it is shows only now
            if found.net is not None and found.machine.linked:
                await found.net.link(found.machine.by_hand("link"))
            found.running, found.used = True, time.monotonic()
        return found

    async def _room(self, wanted: Computer) -> None:
        """Stop those unused longest when there would be too many. One a person has in hand, or that was used or watched
        a moment ago, is left alone."""
        others = [c for c in self._all.values() if c.running and c is not wanted]
        most = min(self.config.most, len(places(self.config))) if self.config.machine == "ready" else self.config.most
        over = len(others) + 1 - most
        if wanted.running or over <= 0:
            return
        moment_ago = time.monotonic() - LEFT_ALONE_S
        free = sorted((c for c in others if c.hand == "agent" and not c.asking and max(c.used, c.watched) < moment_ago),
                      key=lambda c: c.used)
        if len(free) < over:
            raise ComputerRefusedError("all computers of this server are in use; try again later")
        for one in free[:over]:
            await self.stop(one)

    async def stop(self, computer: Computer) -> None:
        async with computer.lock:
            computer.running, computer.hand, computer.shown = False, "agent", False
            computer.desks.clear()
            if computer.net is not None:
                computer.net.by_person = False
            await asyncio.to_thread(computer.machine.stop)
            if computer.net is not None:
                await computer.net.close()

    async def remove(self, person: Principal, thread: str | None = None) -> None:
        """Take the person's computer away, with its files and sign-ins."""
        key = self.key(person, thread)
        found = self._all.pop(key, None)
        folder = (self.root / self.config.folder / key).resolve()
        machine = found.machine if found else self.make(key, folder)
        if found is not None and found.net is not None:
            await found.net.close()
        await asyncio.to_thread(machine.remove)
        await asyncio.to_thread(shutil.rmtree, folder, ignore_errors=True)
        kept_word(folder).unlink(missing_ok=True)

    async def forget(self, thread: str) -> None:
        """What a deleted chat leaves behind: its own computer, and what the person allowed in it."""
        for one in self._all.values():
            one.allowed = {(chat, site) for chat, site in one.allowed if chat != thread}
            one.walls = {(chat, site): n for (chat, site), n in one.walls.items() if chat != thread}
            if one.desks.pop(thread, None) is not None and one.running and one.hand == "agent":
                with contextlib.suppress(KeystoneError):
                    await one.ask("leave", who=thread)
        key = self.key(ANONYMOUS, thread)
        if self.config.ssh.shared:
            return
        if key in self._all or (self.root / self.config.folder / key).exists():
            await self.remove(ANONYMOUS, thread)

    async def _keep_watch(self) -> None:
        while True:
            await asyncio.sleep(LOOK_EVERY_S)
            late = time.monotonic() - self.config.idle_minutes * 60
            for one in [c for c in self._all.values() if c.running and c.used < late]:
                try:
                    await self.stop(one)
                except Exception:
                    log.exception("a computer could not be stopped")

    async def close(self) -> None:
        """Stop those this process started. Their files stay."""
        if self._watch is not None:
            self._watch.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watch
            self._watch = None
        await asyncio.gather(*(self.stop(c) for c in self._all.values() if c.running))
        self._all.clear()
