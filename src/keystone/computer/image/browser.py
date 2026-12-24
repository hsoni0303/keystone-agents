"""The computer's browser: opened with the person's profile, read as text, and worked by the elements of its page."""

from __future__ import annotations

import asyncio
import os
import re
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

from screen import HEIGHT, WIDTH, Refused, mouse, run

HOME = Path(os.environ.get("HOME", "/home/agent"))
SAVED = Path(os.environ.get("KEYSTONE_SAVED", "/home/work/keystone/Downloads"))
"""Where what the browser downloads goes: the terminal reads it there."""
WORK = SAVED.parent
PROXY_PORT = 3128
SETTLE_MS = 5_000
NOTICE_S = 0.3
"""Until the browser says that a click opened a tab or began a download."""
STEP_MS = 10_000
MOST_GIVEN = 50 * 1024 * 1024
HIDDEN = "•••••"

UNDER = """([x, y]) => {
  const left = screenX + (outerWidth - innerWidth) / 2, top = screenY + outerHeight - innerHeight;
  const part = document.elementFromPoint(x - left, y - top);
  const what = part && (part.closest('a, button, input, select, textarea, summary, [role]') || part);
  if (!what) return '';
  const name = what.getAttribute('aria-label') || what.labels?.[0]?.innerText || what.innerText || what.title || '';
  const kinds = {A: 'link', INPUT: 'field', TEXTAREA: 'field'};
  const kind = what.getAttribute('role') || kinds[what.tagName] || what.tagName.toLowerCase();
  return `${kind} “${name.trim().split(/\\s+/).join(' ').slice(0, 80)}”`;
}"""
"""What of a page is at a place of the screen, by the name people see. What a field holds is not told."""


def given(path: str) -> dict[str, Any]:
    """A file for a page. The browser's account can read its own sign-ins too, so only what lies in the work folder is
    given: judged by the file that was opened, wherever a link led."""
    try:
        with (WORK / path).open("rb") as file:
            there = Path(os.readlink(f"/proc/self/fd/{file.fileno()}"))
            if not there.is_relative_to(WORK.resolve()):
                raise Refused(f"{path} is not in {WORK}: only files there can be given to a page")
            if os.fstat(file.fileno()).st_size > MOST_GIVEN:
                raise Refused(f"{path} is larger than {MOST_GIVEN // 1024 ** 2} MB, the most a page is given")
            return {"name": Path(path).name, "mimeType": guess_type(path)[0] or "application/octet-stream",
                    "buffer": file.read()}
    except OSError as exc:
        raise Refused(f"{path} can't be read: {exc.strerror}") from None


class Browser:
    """One browser with one profile, on the screen: the person sees it and can use it too."""

    def __init__(self) -> None:
        self.playwright: Any = None
        self.context: Any = None
        self.page: Any = None
        self.way = ""
        """The word that opens the browser's way to the network. It is told by keystone and held here only: whoever
        uses the terminal has a narrower way."""
        self.saved: list[str] = []
        self.secrets: set[str] = set()
        """What the person typed for the page only. It is taken out of whatever is read afterwards."""

    async def open(self) -> Any:
        if self.context is None:
            from playwright.async_api import async_playwright

            for lock in (HOME / ".browser").glob("Singleton*"):  # left behind when the machine was stopped
                lock.unlink(missing_ok=True)
            self.playwright = self.playwright or await async_playwright().start()
            self.context = await self.playwright.chromium.launch_persistent_context(
                HOME / ".browser", headless=False, no_viewport=True, accept_downloads=True,
                proxy={"server": f"http://127.0.0.1:{PROXY_PORT}", "username": "browser", "password": self.way},
                args=[f"--window-size={WIDTH},{HEIGHT}", "--window-position=0,0", "--disable-quic",
                      "--force-webrtc-ip-handling-policy=disable_non_proxied_udp", "--no-first-run"])
            self.context.set_default_timeout(STEP_MS)
            self.context.on("page", self._opened)
            self.context.on("close", self._closed)
            for page in self.context.pages:
                self._opened(page)
        if not self.context.pages:
            self._opened(await self.context.new_page())
        return self.page

    def _opened(self, page: Any) -> None:
        self.page = page
        page.on("download", lambda d: asyncio.ensure_future(self._save(d)))
        page.on("close", self._left)

    def _left(self, page: Any) -> None:
        if page is self.page and self.context is not None:
            self.page = next(iter(reversed([p for p in self.context.pages if p is not page])), None)

    def _closed(self, _: Any) -> None:
        self.context = self.page = None

    async def _save(self, download: Any) -> None:
        name = Path(download.suggested_filename).name or "download"
        path, n = SAVED / name, 1
        while path.exists():
            path, n = SAVED / f"{Path(name).stem}-{n}{Path(name).suffix}", n + 1
        try:
            await download.save_as(path)
            self.saved.append(str(path))
        except Exception as exc:
            self.saved.append(f"{name} could not be saved: {str(exc).splitlines()[0]}")

    async def settle(self) -> None:
        """Until the page has loaded and is quiet, or for as long as is worth waiting."""
        await asyncio.sleep(NOTICE_S)
        for state in ("domcontentloaded", "networkidle"):
            try:
                await self.page.wait_for_load_state(state, timeout=SETTLE_MS if state != "networkidle" else 1_500)
            except Exception:  # noqa: S110 - a page that never rests is read as it is
                pass

    async def seen(self) -> dict[str, Any]:
        """The page as text, every element that can be used with its `ref`."""
        page = await self.open()
        await self.settle()
        text = await page.aria_snapshot(mode="ai")
        secrets = self.secrets | set(await self._passwords(page))
        written = {way(secret) for secret in secrets for way in (str, quote, quote_plus)}

        def hidden(words: str) -> str:
            """A form may put what was typed into the address, and a page into its title."""
            for one in sorted(written, key=len, reverse=True):
                words = words.replace(one, HIDDEN)
            return words

        saved, self.saved = self.saved, []
        return {"url": hidden(page.url), "title": hidden(await page.title()), "text": hidden(text), "saved": saved,
                "tabs": [{"title": hidden(await p.title()), "url": hidden(p.url), "current": p is page}
                         for p in self.context.pages]}

    @staticmethod
    async def _passwords(page: Any) -> list[str]:
        found: list[str] = []
        for frame in page.frames:
            try:
                found += await frame.evaluate(
                    "[...document.querySelectorAll('input[type=password]')].map(e => e.value).filter(Boolean)")
            except Exception:  # noqa: S112 - a frame that is going away has nothing to hide
                continue
        return found

    async def under(self, place: list[str]) -> str:
        """What of the page the mouse is on; empty where another program lies over it, or the page can't say."""
        try:
            if self.page is None or b"hromium" not in await run("xwininfo", "-tree", "-id", (await mouse())["WINDOW"]):
                return ""
            return str(await asyncio.wait_for(self.page.evaluate(UNDER, [int(n) for n in place]), 2))
        except Exception:
            return ""

    def at(self, ref: str | None) -> Any:
        if not ref or not re.fullmatch(r"(f\d+)?e\d+", ref):
            raise Refused(f"'{ref}' is no element of the page: give a `ref` as it stands there, such as e12")
        return self.page.locator(f"aria-ref={ref}")

    async def act(self, step: dict[str, Any]) -> None:
        do, ref, text = step["do"], step.get("ref"), step.get("text") or ""
        page = await self.open()
        if do == "click":
            await self.at(ref).click()
        elif do == "type":
            await self.at(ref).fill(text)
        elif do == "choose":
            await self.at(ref).select_option(text)
        elif do == "attach":
            await self.at(ref).set_input_files(given(text))
        elif do == "press":
            await (self.at(ref).press(text) if ref else page.keyboard.press(text))
        elif do == "hover":
            await self.at(ref).hover()
        elif do == "scroll":
            await page.mouse.move(WIDTH // 2, HEIGHT // 2)
            await page.mouse.wheel(0, -600 if text == "up" else 600)
        elif do == "back":
            await page.go_back()
        elif do == "wait":
            await asyncio.sleep(min(float(text or 2), 20))
        elif do == "tab":
            pages = self.context.pages
            if not text.isdigit() or not 0 <= int(text) < len(pages):
                raise Refused(f"there is no tab {text}: there are {len(pages)}, the first is 0")
            self.page = pages[int(text)]
            await self.page.bring_to_front()
        else:
            raise Refused(f"a page can't do '{do}'")

    async def secret(self, ref: str, value: str) -> None:
        """Type what only the page may know, and show it as dots."""
        await self.open()
        self.secrets.add(value)
        field = self.at(ref)
        await field.evaluate("e => { e.style.setProperty('-webkit-text-security', 'disc', 'important') }")
        await field.fill(value)
