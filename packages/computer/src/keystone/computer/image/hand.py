"""What works the computer from inside: it starts the screen and the browser, and does what keystone asks, one request
at a time for each chat. It uses nothing of keystone: this file and `browser.py` and `screen.py` beside it are all
there is on the machine.

`hand.py serve` runs for as long as the machine does. `hand.py ask` sends it one request (JSON on standard input) and
prints the answer; `hand.py view` joins standard input and output to the screen (VNC); `hand.py link` carries the way to
the network over them, where keystone can't share a socket with the machine. `hand.py browser` and `hand.py terminal`
are for the buttons of the dock. None of them opens a port that could be reached from outside."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import signal
import sys
import tty
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

sys.path.append(str(Path(__file__).parent))  # `python -I` leaves it out

import screen
from browser import PROXY_PORT, Browser, Desk
from link import Link
from screen import Refused

SOCKET = screen.RUN / "hand.sock"
NET = Path(os.environ.get("KEYSTONE_NET", "/run/net/net.sock"))
"""Where keystone listens for what the machine wants from the network. Without it there is no network."""
LONGEST = 64 * 1024 * 1024
TERMINAL = b"TERMINAL * HTTP/1.1\r\n\r\n"
"""What asks keystone for a terminal where commands run. No page can have a browser say this: it always names a site."""
ON_A_PAGE = {"look", "open", "act", "secret", "where"}
"""What a chat does on its own page (`who`), while others do so on theirs."""
ON_ALL = {"screen", "point", "where", "handed", "show", "leave"}
"""What the whole machine is needed for: it waits until nobody is on a page."""
A_CAPTCHA = "a captcha asks for a human there, and it was left alone"


class Hand:
    def __init__(self) -> None:
        self.browser = Browser()
        self.one = asyncio.Lock()

    async def answer(self, asked: dict[str, Any]) -> dict[str, Any]:
        do, who = asked.pop("ask"), asked.pop("who", None) or ""
        self.browser.way = asked.pop("way", None) or self.browser.way
        if do == "glance":
            return {"picture": base64.b64encode(await self.browser.desk(who).glance()).decode()}
        if do in ON_A_PAGE and not asked.get("screen"):
            async with self.one:  # nobody has the whole of it now
                desk = self.browser.desk(who)
            async with desk.lock:
                return dict(await getattr(self, f"do_{do}")(desk, **asked))
        if do not in ON_ALL:
            raise Refused(f"there is no '{do}' here")
        async with self.one, AsyncExitStack() as others:
            for desk in list(self.browser.desks.values()):
                await others.enter_async_context(desk.lock)
            return dict(await getattr(self, f"do_{do}")(self.browser.desk(who or self.browser.front), **asked))

    async def do_where(self, desk: Desk, steps: list[dict[str, Any]] | None = None, screen: bool = False
                       ) -> dict[str, Any]:
        """The page's address, and whether these steps would answer a captcha as things are now."""
        page, asks = desk.page, desk.asks_there if screen else desk.asks_for_human
        captcha = False
        for step in steps or ():
            try:
                captcha = captcha or await asks(step)
            except Exception:  # noqa: S112 - what is not there is said when the step is taken
                continue
        return {"url": page.url if page is not None else None, "captcha": captcha}

    async def do_handed(self, _: Desk, to: str) -> dict[str, Any]:
        """The person took the machine in hand, or gave it back."""
        await self.browser.handed(to)
        return {}

    async def do_show(self, desk: Desk, raised: bool = True) -> dict[str, Any]:
        await self.browser.show(desk.who, raised=raised)
        return {}

    async def do_leave(self, desk: Desk) -> dict[str, Any]:
        await self.browser.leave(desk.who)
        return {}

    async def do_look(self, desk: Desk, html: bool = False) -> dict[str, Any]:
        return await desk.seen(html=html)

    async def do_open(self, desk: Desk, url: str, html: bool = False) -> dict[str, Any]:
        """`html`: the page's own markup as well, for a reader that knows it."""
        page = await desk.open()
        wrong = None
        try:
            answer = await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            wrong = f"the site answered {answer.status}" if answer is not None and answer.status >= 400 else None
        except Exception as exc:
            wrong = str(exc).splitlines()[0]
            if "Download is starting" in wrong:
                wrong = None
                await asyncio.sleep(1)
        return await desk.seen(html=html) | {"wrong": wrong}

    async def do_act(self, desk: Desk, steps: list[dict[str, Any]], site: str | None = None, captcha: bool = False
                     ) -> dict[str, Any]:
        """`site`: the only one these steps are meant for; when the page is another by now, nothing is done.
        `captcha`: they may answer one."""
        page = await desk.open()
        done, wrong = 0, None
        for step in steps:
            here = re.sub(r"^[a-z]+://([^/:]+).*$", r"\1", page.url, flags=re.DOTALL)
            if site is not None and here != site:
                wrong = f"the page is on {here} now, not on {site}"
                break
            try:
                if not captcha and await desk.asks_for_human(step):
                    raise Refused(A_CAPTCHA)
                await desk.act(step)
            except Refused as exc:
                wrong = str(exc)
                break
            except Exception as exc:
                wrong = re.split(r"\nCall log", str(exc))[0].strip()[:400]
                break
            done += 1
            await desk.settle()
            page = await desk.open()
        return await desk.seen() | {"done": done, "wrong": wrong}

    async def do_secret(self, desk: Desk, ref: str, value: str) -> dict[str, Any]:
        await desk.secret(ref, value)
        return {}

    async def do_screen(self, desk: Desk) -> dict[str, Any]:
        await self._in_front(desk)
        return await screen.picture()

    async def _in_front(self, desk: Desk) -> None:
        """The screen is one: whoever looks at it or uses it has their page there."""
        if desk.who != self.browser.front:
            await self.browser.show(desk.who, raised=False)

    async def do_point(self, desk: Desk, steps: list[dict[str, Any]], captcha: bool = False) -> dict[str, Any]:
        """Mouse and keyboard, for what is no web page. Places are pixels."""
        await self._in_front(desk)
        done, wrong, hit = 0, None, []
        for step in steps:
            try:
                if not captcha and await desk.asks_there(step):
                    raise Refused(A_CAPTCHA)
                hit += await self._point(desk, step)
            except Refused as exc:
                wrong = str(exc)
                break
            done += 1
            await asyncio.sleep(0.3)
        await asyncio.sleep(0.5)
        return await screen.picture() | {"done": done, "wrong": wrong, "hit": hit}

    async def _point(self, desk: Desk, step: dict[str, Any]) -> list[str]:
        """What of a web page it pointed at, as far as that can be said."""
        do, place = step["do"], [str(step["x"]), str(step["y"])] if step.get("x") is not None else []
        if place:
            await screen.point_to(place)
        on = await desk.under(place) if place and do != "drag" else ""
        await screen.use(step)
        return [f"{do} on {on}"] if on else []

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            asked = json.loads(await reader.readline())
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


async def ask(asked: dict[str, Any] | None = None) -> None:
    reader, writer = await asyncio.open_unix_connection(SOCKET, limit=LONGEST)
    writer.write(json.dumps(asked or json.loads(sys.stdin.buffer.read())).encode() + b"\n")
    await writer.drain()
    sys.stdout.buffer.write(await reader.readline())


async def pipes() -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Standard input and output."""
    loop, given = asyncio.get_running_loop(), asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(given), sys.stdin)
    transport, protocol = await loop.connect_write_pipe(asyncio.streams.FlowControlMixin, sys.stdout)
    return given, asyncio.StreamWriter(transport, protocol, None, loop)


async def link() -> None:
    way = Link(*await pipes())
    NET.unlink(missing_ok=True)  # noqa: ASYNC240 - nothing else runs yet
    await asyncio.start_unix_server(way.begin, NET)
    await way.run()


async def view() -> None:
    far, near = await asyncio.open_unix_connection(screen.SCREEN)
    given, out = await pipes()
    await asyncio.wait([asyncio.create_task(join(given, near)), asyncio.create_task(join(far, out))],
                       return_when=asyncio.FIRST_COMPLETED)


async def browser() -> None:
    await ask({"ask": "show"})


async def terminal() -> None:
    """A terminal on this screen, whose commands run where the agent's do."""
    tty.setraw(0)
    far, near = await asyncio.open_connection("127.0.0.1", PROXY_PORT)
    near.write(TERMINAL)
    given, out = await pipes()
    await asyncio.wait([asyncio.create_task(join(given, near)), asyncio.create_task(join(far, out))],
                       return_when=asyncio.FIRST_COMPLETED)


if __name__ == "__main__":
    asyncio.run({"serve": serve, "ask": ask, "view": view, "link": link, "browser": browser,
                 "terminal": terminal}[sys.argv[1]]())
