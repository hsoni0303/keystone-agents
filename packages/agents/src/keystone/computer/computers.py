"""The computers of a project: each person's own, started when an agent first needs it, stopped when nobody has used it
for a while, and never used by the agent while the person has it in hand."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import takewhile
from pathlib import Path
from typing import Any, Literal

from keystone.computer.config import ComputerConfig
from keystone.computer.machine import ComputerError, ComputerRefusedError, DockerMachine, Machine
from keystone.computer.net import Net, kept_word
from keystone.computer.ssh import SshMachine
from keystone.core.addresses import host_of
from keystone.core.plugins import build_impl
from keystone.core.principal import ANONYMOUS, Principal

log = logging.getLogger("keystone.computer")
LOOK_EVERY_S = 30.0
_MARKS = r"(?: \[[\w-]+(?:=[^\]\"\n]*)?\])*? \[ref={ref}\]"
"""What the browser says of an element, right after its name. Whatever stands further on is the page's own text, and a
page may write "[ref=e5]" there."""
_ROLE = r"^(?P<in> *)- '?(?P<role>[\w-]+)(?: \"(?P<name>(?:[^\"\\]|\\.)*)\")?" + _MARKS
_LINK = (r"^(?P<in> *)- '?link(?: \"(?:[^\"\\]|\\.)*\")?" + _MARKS + r"[^\n]*\n(?:(?P=in) +(?!- /url:)[^\n]*\n)*?"
         r"(?P=in) +- /url: (?P<to>[^\n]*)")
_PRESSED = re.compile(r" *- '?(?:(?:button|link|menuitem|option|tab|switch|checkbox|radio)\b|.*\[cursor=pointer\])")
_RUNS = re.compile(r"[\"']?\s*(?:javascript|data|vbscript|blob):", re.IGNORECASE)

Hand = Literal["agent", "person"]


@dataclass
class Computer:
    key: str
    machine: Machine
    net: Net | None
    owner: str
    """The hash of the person it belongs to."""
    hand: Hand = "agent"
    """Who works it now."""
    used: float = field(default_factory=time.monotonic)
    allowed: set[tuple[str, str]] = field(default_factory=set)
    """(chat, site): where the person let agents type and click."""
    page: str = ""
    """The page as an agent last read it: what a `ref` stands for."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    running: bool = False

    async def ask(self, what: str, **fields: Any) -> dict[str, Any]:
        """A request to its browser or screen."""
        self.used = time.monotonic()
        async with self.lock:
            if self.net is not None:
                fields["way"] = self.net.word
            found = await self.machine.ask(what, **fields)
        if "text" in found:
            self.page = found["text"]
        return found

    async def enter(self, ref: str, value: str, site: str) -> None:
        """Type what the person gave into a field of the page, if it is still the site they were asked about. The value
        is kept nowhere, and what an agent reads of the page shows dots in its place."""
        url = (await self.ask("where"))["url"] or ""
        if not site or host_of(url) != site:
            raise ComputerRefusedError(f"the page is no longer on {site or 'that site'}: nothing was typed")
        await self.ask("secret", ref=ref, value=value)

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
        """Whether a `ref` is a link to an address. Pages also make buttons of links that lead nowhere."""
        found = re.search(_LINK.replace("{ref}", re.escape(ref or "-")), self.page, re.MULTILINE)
        return found is not None and found["to"].strip("\"' ") not in ("", "#") and not _RUNS.match(found["to"])


class Computers:
    def __init__(self, config: ComputerConfig, root: Path) -> None:
        self.config, self.root = config, root
        self.make: Callable[[str, Path], Machine] = self._machine
        self._all: dict[str, Computer] = {}
        self._watch: asyncio.Task[None] | None = None
        self._starting = asyncio.Lock()

    def _machine(self, key: str, net: Path) -> Machine:
        if self.config.machine == "docker":
            return DockerMachine(key, self.config, net)
        if self.config.machine == "ssh":
            return SshMachine(key, self.config, net)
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
                net = Net(folder, self.config) if machine.through_us else None
                found = self._all[key] = Computer(key, machine, net, person.hashed_id())
            await self._room(found)
            self._watch = self._watch or asyncio.create_task(self._keep_watch())
        async with found.lock:
            if found.net is not None:
                await found.net.open()
            await asyncio.to_thread(found.machine.start)
            found.running, found.used = True, time.monotonic()
        return found

    async def _room(self, wanted: Computer) -> None:
        """Stop those unused longest when there would be too many. One a person has in hand is left alone."""
        others = [c for c in self._all.values() if c.running and c is not wanted]
        over = len(others) + 1 - self.config.most
        if wanted.running or over <= 0:
            return
        free = sorted((c for c in others if c.hand == "agent"), key=lambda c: c.used)
        if len(free) < over:
            raise ComputerRefusedError("all computers of this server are in use; try again later")
        for one in free[:over]:
            await self.stop(one)

    async def stop(self, computer: Computer) -> None:
        async with computer.lock:
            computer.running, computer.hand = False, "agent"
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
