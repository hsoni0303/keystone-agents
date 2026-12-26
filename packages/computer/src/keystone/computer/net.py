"""A computer's only way to the network: a proxy in this process, reached through a socket in a folder the computer
sees. It lets through what the project allows and connects to the very address it checked. Private addresses, this
machine's own among them, are refused, so a page can't use the computer to look around inside."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import logging
import os
import re
import secrets
import socket
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from urllib.parse import urlsplit

from keystone.computer.config import ComputerConfig
from keystone.computer.greeting import NoGreetingError, greeting
from keystone.computer.image.link import Link
from keystone.core.addresses import on_site
from keystone.core.errors import PermissionDeniedError
from keystone.core.folders import put_whole
from keystone.core.http import public_address

log = logging.getLogger("keystone.computer")
PORTS = frozenset({80, 443})
HEAD_BYTES = 65_536
CONNECT_S = 15
TERMINAL = b"TERMINAL * HTTP/1.1\r\n\r\n"
"""As `image/hand.py` says it. A browser always names a site there, so no page can open one."""


def kept_word(folder: Path) -> Path:
    """Beside the folder, not in it: the computer sees what is in it, and its terminal has a narrower way out."""
    return folder.with_name(f"{folder.name}.word")


class Net:
    def __init__(self, folder: Path, config: ComputerConfig, blocked: Sequence[str] = ()) -> None:
        self.folder, self.config = folder, config
        self.at = folder
        """Where the socket lies: the computer sees what is in there."""
        self.blocked, self.by_person = list(blocked), False
        """Sites closed to agents, and whether the person has the computer in hand, to whom they are open."""
        self.terminal: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]] | None = None
        """What serves the terminal of the desktop, where there is one."""
        self._unreached: dict[tuple[str, int], None] = {}
        """Hosts, each with its port, that there was no way to when they were last asked for."""
        self._server: asyncio.Server | None = None
        self._pipe: asyncio.subprocess.Process | None = None
        self._linked: asyncio.Task[None] | None = None

    async def link(self, command: Sequence[str]) -> None:
        """Serve a computer we share no socket with, over a pipe to it: `command` runs its end. Nothing is done while
        that works."""
        if self._linked is not None and not self._linked.done():
            return
        self._pipe = pipe = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        assert pipe.stdin is not None
        assert pipe.stdout is not None

        async def opened(id: int) -> None:
            ours, theirs = socket.socketpair()
            serving = asyncio.create_task(self._serve(*await asyncio.open_connection(sock=ours, limit=HEAD_BYTES)))
            await link.carry(id, *await asyncio.open_connection(sock=theirs))
            await serving

        link = Link(pipe.stdout, pipe.stdin, opened)
        self._linked = asyncio.create_task(link.run())

    @property
    def word(self) -> str:
        """What the browser says to be let through as the browser. It outlives this process, as the browser may."""
        kept = kept_word(self.folder)
        if not kept.exists():
            kept.parent.mkdir(parents=True, exist_ok=True)
            with put_whole(kept) as path:
                path.write_text(secrets.token_urlsafe(24))
        return kept.read_text()

    @property
    def socket(self) -> Path:
        return self.at / "net.sock"

    async def open(self, at: Path | None = None) -> None:
        """Listen, unless that is done already: here, or by another server for the same computer."""
        self.at = at or self.folder
        self.at.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            _, writer = await self._reach()
            writer.close()
            return
        await self.close()
        folder = os.open(self.at, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # by the folder's number: the path of a socket may have 107 characters only
            path = f"/proc/self/fd/{folder}/net.sock"
            self.socket.unlink(missing_ok=True)
            self._server = await asyncio.start_unix_server(self._serve, path, limit=HEAD_BYTES)
        finally:
            os.close(folder)
        self.socket.chmod(0o666)

    async def _reach(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        folder = os.open(self.at, os.O_RDONLY | os.O_DIRECTORY)
        try:
            return await asyncio.open_unix_connection(f"/proc/self/fd/{folder}/net.sock")
        finally:
            os.close(folder)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._pipe is not None:
            with contextlib.suppress(ProcessLookupError):
                self._pipe.kill()
            await self._pipe.wait()
            self._pipe = None
        if self._linked is not None:
            await asyncio.wait([self._linked])
            self._linked = None

    def check(self, host: str, port: int, *, browser: bool) -> str:
        """The address to connect to; an error says why there is none."""
        url = f"https://{f'[{host}]' if ':' in host else host}:{port}"
        if not self.config.internet:
            raise PermissionDeniedError("this computer has no internet")
        if port not in PORTS:
            raise PermissionDeniedError(f"port {port} is closed", fix="only 80 and 443 are open")
        if not self.by_person and on_site(url, self.blocked):
            raise PermissionDeniedError(f"{host} is closed to agents here")
        if (browser and self.config.sites and not on_site(url, self.config.sites)) or (
                not browser and not on_site(url, self.config.terminal_sites)):
            who = "this computer" if browser else "the terminal"
            raise PermissionDeniedError(f"{host} is not among the sites {who} may reach")
        return public_address(url, allow_networks=self.config.allow_networks)

    def reached(self, url: str) -> bool:
        """Whether a page came from its site: where there was no way to it, what the browser shows under that address
        is our own refusal, and the site heard nothing of it."""
        asked = urlsplit(url)
        return (asked.hostname or "", asked.port or (443 if asked.scheme == "https" else 80)) not in self._unreached

    def limited(self, *, browser: bool) -> bool:
        """Whether it may reach some sites only. Then the site named to us must be the one that is greeted."""
        return bool(self.config.sites) or not browser

    def _pass_word(self) -> bytes:
        return b"Basic " + base64.b64encode(f"browser:{self.word}".encode())

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._pass(reader, writer)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, ValueError) as exc:
            log.debug("the computer's connection ended: %s", exc)
        finally:
            writer.close()

    async def _pass(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        if head == TERMINAL and self.terminal is not None:
            await self.terminal(reader, writer)
            return
        line, _, rest = head.partition(b"\r\n")
        method, target, version = line.decode("latin-1").split(" ", 2)
        tunnel = method == "CONNECT"
        asked = urlsplit(f"//{target}" if tunnel else target)
        host, port = asked.hostname or "", asked.port or (443 if tunnel else 80)
        said = re.search(rb"^proxy-authorization:\s*(.+?)\s*$", rest, re.IGNORECASE | re.MULTILINE)
        browser = said is not None and secrets.compare_digest(said.group(1), self._pass_word())
        if said is None and re.search(rb"^user-agent:.*Chrome/", rest, re.IGNORECASE | re.MULTILINE):
            writer.write(b"HTTP/1.1 407 Say who you are\r\nProxy-Authenticate: Basic realm=\"keystone\"\r\n"
                         b"Content-Length: 0\r\nConnection: close\r\n\r\n")  # a browser says it only when asked
            return
        try:
            address = await asyncio.to_thread(self.check, host, port, browser=browser)
            far, near = await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_S)
        except PermissionDeniedError as exc:
            self._unreached[host, port] = None
            await _say(writer, "403 Refused", exc.message)
            return
        except (OSError, TimeoutError):
            self._unreached[host, port] = None
            await _say(writer, "502 Bad Gateway", f"{host} doesn't answer")
            return
        self._unreached.pop((host, port), None)
        if tunnel:
            writer.write(b"HTTP/1.1 200 Connected\r\n\r\n")
            if self.limited(browser=browser):
                try:
                    greeted, name = await asyncio.wait_for(greeting(reader), CONNECT_S)
                except (NoGreetingError, UnicodeError):
                    name = greeted = None
                if greeted is None or name not in (host, None if _is_address(host) else host):
                    near.close()
                    return
                near.write(greeted)
        else:
            path = asked.path or "/"
            path += f"?{asked.query}" if asked.query else ""
            kept = [h for h in rest.split(b"\r\n")
                    if h and not h.lower().startswith((b"proxy-", b"connection:", b"host:"))]
            near.write(b"\r\n".join([f"{method} {path} {version}".encode("latin-1"), f"Host: {asked.netloc}".encode(),
                                     *kept, b"Connection: close", b"", b""]))
        await asyncio.gather(join(reader, near), join(far, writer))


def _is_address(host: str) -> bool:
    """Whether a host is given by number. Such a one is never named in a greeting."""
    with contextlib.suppress(ValueError):
        return bool(ipaddress.ip_address(host))
    return False


async def _say(writer: asyncio.StreamWriter, status: str, why: str) -> None:
    body = why.encode()
    writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
                 "Connection: close\r\n\r\n".encode() + body)
    await writer.drain()


async def join(one: asyncio.StreamReader, other: asyncio.StreamWriter) -> None:
    try:
        while data := await one.read(HEAD_BYTES):
            other.write(data)
            await other.drain()
    except OSError:
        pass
    finally:
        other.close()
