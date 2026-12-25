"""What works the computer from inside: it starts the screen and the browser, and does what keystone asks, one request
at a time. It uses nothing of keystone: this file and `browser.py` and `screen.py` beside it are all there is on the
machine.

`hand.py serve` runs for as long as the machine does. `hand.py ask` sends it one request (JSON on standard input) and
prints the answer; `hand.py view` joins standard input and output to the screen (VNC). None of them opens a port that
could be reached from outside."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import sys
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parent))  # `python -I` leaves it out

import screen
from browser import PROXY_PORT, Browser
from screen import Refused

SOCKET = screen.RUN / "hand.sock"
NET = Path(os.environ.get("KEYSTONE_NET", "/run/net/net.sock"))
"""Where keystone listens for what the machine wants from the network. Without it there is no network."""
LONGEST = 64 * 1024 * 1024


class Hand:
    def __init__(self) -> None:
        self.browser = Browser()
        self.one = asyncio.Lock()

    async def answer(self, asked: dict[str, Any]) -> dict[str, Any]:
        do = asked.pop("ask")
        self.browser.way = asked.pop("way", None) or self.browser.way
        known = {"look", "open", "act", "secret", "screen", "point", "where"}
        if do not in known:
            raise Refused(f"there is no '{do}' here")
        found: dict[str, Any] = await getattr(self, f"do_{do}")(**asked)
        return found

    async def do_where(self) -> dict[str, Any]:
        page = self.browser.page
        return {"url": page.url if page is not None else None}

    async def do_look(self) -> dict[str, Any]:
        return await self.browser.seen()

    async def do_open(self, url: str) -> dict[str, Any]:
        page = await self.browser.open()
        wrong = None
        try:
            answer = await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            wrong = f"the site answered {answer.status}" if answer is not None and answer.status >= 400 else None
        except Exception as exc:
            wrong = str(exc).splitlines()[0]
            if "Download is starting" in wrong:
                wrong = None
                await asyncio.sleep(1)
        return await self.browser.seen() | {"wrong": wrong}

    async def do_act(self, steps: list[dict[str, Any]], site: str | None = None) -> dict[str, Any]:
        """`site`: the only one these steps are meant for; when the page is another by now, nothing is done."""
        page = await self.browser.open()
        done, wrong = 0, None
        for step in steps:
            here = re.sub(r"^[a-z]+://([^/:]+).*$", r"\1", page.url, flags=re.DOTALL)
            if site is not None and here != site:
                wrong = f"the page is on {here} now, not on {site}"
                break
            try:
                await self.browser.act(step)
            except Refused as exc:
                wrong = str(exc)
                break
            except Exception as exc:
                wrong = re.split(r"\nCall log", str(exc))[0].strip()[:400]
                break
            done += 1
            await self.browser.settle()
            page = self.browser.page or await self.browser.open()
        return await self.browser.seen() | {"done": done, "wrong": wrong}

    async def do_secret(self, ref: str, value: str) -> dict[str, Any]:
        await self.browser.secret(ref, value)
        return {}

    async def do_screen(self) -> dict[str, Any]:
        return await screen.picture()

    async def do_point(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        """Mouse and keyboard, for what is no web page. Places are pixels."""
        done, wrong, hit = 0, None, []
        for step in steps:
            try:
                hit += await self._point(step)
            except Refused as exc:
                wrong = str(exc)
                break
            done += 1
            await asyncio.sleep(0.3)
        await asyncio.sleep(0.5)
        return await screen.picture() | {"done": done, "wrong": wrong, "hit": hit}

    async def _point(self, step: dict[str, Any]) -> list[str]:
        """What of a web page it pointed at, as far as that can be said."""
        do, place = step["do"], [str(step["x"]), str(step["y"])] if step.get("x") is not None else []
        if place:
            await screen.point_to(place)
        on = await self.browser.under(place) if place and do != "drag" else ""
        await screen.use(step)
        return [f"{do} on {on}"] if on else []

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            asked = json.loads(await reader.readline())
            async with self.one:
                answer = await self.answer(asked)
        except Refused as exc:
            answer = {"error": str(exc)}
        except Exception as exc:
            answer = {"error": f"{type(exc).__name__}: {str(exc).splitlines()[0][:300] if str(exc) else ''}"}
        writer.write(json.dumps(answer).encode() + b"\n")
        try:
            await writer.drain()
        except ConnectionError:
            pass
        writer.close()


async def to_net(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        far, near = await asyncio.open_unix_connection(NET)
    except OSError:
        writer.write(b"HTTP/1.1 502 No network\r\nContent-Length: 0\r\n\r\n")
        writer.close()
        return
    await asyncio.gather(join(reader, near), join(far, writer))


async def join(one: asyncio.StreamReader, other: asyncio.StreamWriter) -> None:
    try:
        while data := await one.read(65_536):
            other.write(data)
            await other.drain()
    except (ConnectionError, BrokenPipeError):
        pass
    finally:
        other.close()


async def serve() -> None:
    SOCKET.unlink(missing_ok=True)
    shown = await screen.begin()
    await asyncio.start_server(to_net, "127.0.0.1", PROXY_PORT)
    await asyncio.start_unix_server(Hand().serve, SOCKET, limit=LONGEST)
    SOCKET.chmod(0o600)
    stopped = asyncio.Event()
    for sign in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sign, stopped.set)
    await asyncio.wait([asyncio.create_task(stopped.wait()), asyncio.create_task(shown.wait())],
                       return_when=asyncio.FIRST_COMPLETED)


async def ask() -> None:
    reader, writer = await asyncio.open_unix_connection(SOCKET, limit=LONGEST)
    writer.write(json.dumps(json.loads(sys.stdin.buffer.read())).encode() + b"\n")
    await writer.drain()
    sys.stdout.buffer.write(await reader.readline())


async def view() -> None:
    far, near = await asyncio.open_unix_connection(screen.SCREEN)
    loop = asyncio.get_running_loop()
    given = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(given), sys.stdin)
    transport, protocol = await loop.connect_write_pipe(asyncio.streams.FlowControlMixin, sys.stdout)
    out = asyncio.StreamWriter(transport, protocol, None, loop)
    await asyncio.wait([asyncio.create_task(join(given, near)), asyncio.create_task(join(far, out))],
                       return_when=asyncio.FIRST_COMPLETED)


if __name__ == "__main__":
    asyncio.run({"serve": serve, "ask": ask, "view": view}[sys.argv[1]]())
