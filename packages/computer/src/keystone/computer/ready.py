"""Computers that stand ready: containers the operator starts with compose (`keystone computer compose` prints the
file), so that the service needs no rights on Docker, which are much the same as being root on the server. A person is
given a free one; when it is given back the containers end, and Docker starts them anew, empty.

Each is two containers. Commands run in one that has no way to the network at all, not even through us; the browser is
in the other, and reaches the network through the proxy here (`net.py`). So code a model wrote never runs beside a page
from the internet."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import stat
import sys
import time
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from keystone.computer.config import ComputerConfig
from keystone.computer.image import place
from keystone.computer.machine import HAND_USER, START_S, WORK, WORK_USER, ComputerError, ComputerRefusedError, Machine
from keystone.core.shell import ShellSandbox

BROWSER, COMMANDS, NET = "browser", "commands", "net"
SOCKET = place.SOCKET.name
ANSWERS_S = 5.0
FULL = "all computers of this server are in use; try again later"


def places(config: ComputerConfig) -> list[Path]:
    """The folders of the computers that stand ready."""
    folder = Path(config.ready.folder)
    return sorted(p for p in folder.iterdir() if (p / COMMANDS).is_dir()) if folder.is_dir() else []


class Part(ShellSandbox):
    """One of the containers, while it is ours: it is given once in its life, and ends when we let go of it."""

    def __init__(self, folder: Path, line: socket.socket, born: str, compiled: Path) -> None:
        self.socket, self.line, self.born, self.compiled = folder / SOCKET, line, born, compiled

    @classmethod
    def taken(cls, folder: Path, compiled: Path) -> Part | None:
        """None: somebody else has it. An error (`OSError`, `ValueError`): it is just starting."""
        there = folder / SOCKET
        if not stat.S_ISSOCK(there.lstat().st_mode):  # what runs there can write in its folder, a link too
            raise ConnectionRefusedError
        line = socket.socket(socket.AF_UNIX)
        try:
            line.settimeout(ANSWERS_S)
            line.connect(str(there))
            line.sendall(b'{"do": "take"}\n')
            said = json.loads(line.recv(place.PIECE))
        except (OSError, ValueError):
            line.close()
            raise
        if "born" in said:
            line.settimeout(None)  # else a look at whether it has ended waits, and takes that for its end
            return cls(folder, line, str(said["born"]), compiled)
        line.close()
        return None

    @property
    def id(self) -> str:
        return str(self.socket.parent)

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return [sys.executable, "-I", "-X", f"pycache_prefix={self.compiled}", str(place.__file__), "on",
                str(self.socket), self.born, *command]

    def lost(self) -> bool:
        """It ended by itself."""
        try:
            return not self.line.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except BlockingIOError:
            return False
        except OSError:
            return True

    def leave(self) -> None:
        """Give it back, and wait until it has ended."""
        with contextlib.suppress(OSError):
            self.line.settimeout(ANSWERS_S)
            self.line.shutdown(socket.SHUT_WR)
            self.line.recv(1)
        self.line.close()


class ReadyMachine(Machine):
    through_us = True

    def __init__(self, owner: str, config: ComputerConfig, folder: Path) -> None:
        self.owner, self.config = owner, config
        self.compiled = folder.with_name("python")
        """Where Python keeps what it compiled of `place.py` and its own library, which a container's image often lacks:
        each command would wait a quarter of a second for it."""
        self.longest_s = config.command_s
        self.desktop = config.desktop
        self.place: Path | None = None
        self.parts: dict[str, Part] = {}

    @property
    def id(self) -> str:
        return self.place.name if self.place else "a computer that stands ready"

    @property
    def life(self) -> str:
        return self.parts[COMMANDS].born if self.parts else ""

    @property
    def net(self) -> Path | None:
        """Where the browser finds our proxy."""
        return self.place / NET if self.place else None

    def _part(self, name: str) -> Part:
        if name not in self.parts:
            raise ComputerError("the computer is not on")
        return self.parts[name]

    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        return self._part(COMMANDS).on_it(command, given=given)

    def by_hand(self, what: str) -> list[str]:
        return self._part(BROWSER).on_it([self.python, "-I", self.hand, what], given=True)

    def start(self) -> None:
        if self.parts and not any(part.lost() for part in self.parts.values()):
            return
        self.stop()
        end = time.monotonic() + START_S
        while not self._take():
            if time.monotonic() > end:
                raise ComputerError("no computer that stands ready answers", fix="look at the containers of the "
                                    "compose file: `docker compose ps`")
            time.sleep(0.2)
        up = self._part(BROWSER).on_it(["test", "-S", "/run/keystone/hand.sock"])
        while self.said(up)[0]:
            if time.monotonic() > end or self._part(BROWSER).lost():
                self.stop()
                raise ComputerError("the computer started, but its screen did not come up")
            time.sleep(0.1)

    def _take(self) -> bool:
        """Take the first computer whose containers are both free. False: one may be free in a moment."""
        starting = False
        for one in places(self.config):
            parts: dict[str, Part] = {}
            for name in (COMMANDS, BROWSER):
                try:
                    part = Part.taken(one / name, self.compiled)
                except (OSError, ValueError):
                    starting, part = True, None
                if part is None:
                    break
                parts[name] = part
            if len(parts) == 2:
                self.place, self.parts = one, parts
                return True
            for part in parts.values():
                part.leave()
        if not starting:
            raise ComputerRefusedError(FULL)
        return False

    def stop(self) -> None:
        for part in self.parts.values():
            part.leave()
        self.place, self.parts = None, {}

    def remove(self) -> None:
        self.stop()

    def handed(self, to: Literal["agent", "person"]) -> None:
        """The person finds the files on the desktop, though the commands' container is another one."""
        if to == "person" and self.desktop and self.parts:
            code, packed = self.raw(self.on_it(["tar", "--create", "--exclude=*.desktop", "--exclude=./Downloads",
                                                "."]))
            if not code:
                self.raw(self._part(BROWSER).on_it(["tar", "--extract", "--no-same-owner"], given=True), given=packed)

    async def ask(self, what: str, *, seconds: float = 120, **fields: Any) -> dict[str, Any]:
        """As one computer: a file for a page comes from where commands run, and a download goes there."""
        for step in fields.get("steps") or ():
            if what == "act" and step.get("do") == "attach":
                await asyncio.to_thread(self._carried, COMMANDS, BROWSER, step.get("text") or "")
        answer = await super().ask(what, seconds=seconds, **fields)
        for saved in answer.get("saved") or ():
            await asyncio.to_thread(self._carried, BROWSER, COMMANDS, saved)
        return answer

    def _carried(self, one: str, other: str, path: str) -> None:
        whole = PurePosixPath(WORK) / path
        if ".." in whole.parts or not whole.is_relative_to(WORK):
            return
        [got] = self._part(one).download_files([str(whole)])
        if got.content is not None:
            self._part(other).upload_files([(str(whole), got.content)])


def compose(config: ComputerConfig, count: int) -> str:
    """The compose file with `count` computers, as the project's `computer:` section describes them."""
    text = files("keystone.computer").joinpath("compose.yaml").read_text("utf-8")
    c = config.docker
    if c.runtime is None:
        text = text.replace("  runtime: <RUNTIME>\n", "")
    head, _, one = text.partition("# --- each computer\n")
    one, _, volumes = one.partition("# --- volumes\n")
    for name, value in {"IMAGE": c.image, "CPUS": f"{c.cpus:g}", "MEMORY": f"{c.memory_mb}m",
                        "PROCESSES": str(c.processes), "SCREEN": config.screen,
                        "DESKTOP": "1" if config.desktop else "",
                        "RUNTIME": c.runtime or "", "FOLDER": config.ready.folder, "HAND_USER": str(HAND_USER),
                        "WORK_USER": str(WORK_USER), "HALF": f"{c.memory_mb // 2}m",
                        "QUARTER": f"{c.memory_mb // 4}m"}.items():
        head, one, volumes = (part.replace(f"<{name}>", value) for part in (head, one, volumes))
    numbers = [str(n) for n in range(1, count + 1)]
    mounted = [line for line in head.splitlines() if "<N>" in line]
    for line in mounted:
        head = head.replace(line, "\n".join(line.replace("<N>", n) for n in numbers))
    return (head + "".join(one.replace("<N>", n) for n in numbers) + "volumes:\n"
            + "".join(volumes.replace("<N>", n) for n in numbers))
