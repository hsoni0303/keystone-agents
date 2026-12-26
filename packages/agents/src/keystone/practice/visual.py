"""Opt-in, closed set of synthetic visual UI exercises."""
from __future__ import annotations

import asyncio
import base64
import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from playwright.async_api import Page, Route, async_playwright

from .fixtures import CARDS, card

if TYPE_CHECKING:
    from keystone.models import ModelProvider

URL = "https://practice.invalid/card"
RULES = {
    "text": ("fill", "one to eight uppercase ASCII letters"),
    "choice": ("choose", "1 for left or 2 for right"),
    "slider": ("slide", "an integer from 0 to 10"),
    "rotation": ("rotate", "number of clockwise quarter turns, 0 to 3"),
}


class Vision(Protocol):
    async def propose(self, kind: str, png: bytes) -> str: ...


@dataclass
class KeystoneVision:
    models: ModelProvider
    name: str | None = None

    async def propose(self, kind: str, png: bytes) -> str:
        operation, description = RULES[kind]
        prompt = (f'Read this synthetic practice card. Return only JSON with "do" equal to '
                  f'"{operation}" and "value" equal to {description}. Return null if unsure.')
        image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        message = {"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": image}},
            {"type": "text", "text": prompt},
        ]}
        reply = await self.models.get(self.name, "low").ainvoke([message])
        return str(reply.text)


@dataclass(frozen=True)
class Result:
    status: str
    attempts: int
    reason: str


def validate(kind: str, raw: str) -> str | int:
    if not isinstance(raw, str) or len(raw) > 128:
        raise ValueError("invalid response")
    action = json.loads(raw)
    if (not isinstance(action, dict) or set(action) != {"do", "value"}
            or action["do"] != RULES[kind][0]):
        raise ValueError("invalid action")
    value = action["value"]
    if kind == "text":
        if isinstance(value, str) and re.fullmatch("[A-Z]{1,8}", value):
            return value
    elif type(value) is int and value in {
        "choice": range(1, 3), "slider": range(11), "rotation": range(4)
    }[kind]:
        return value
    raise ValueError("invalid value")


async def observe(page: Page) -> str:
    if page.url != URL or len(page.frames) != 1:
        raise ValueError("unexpected document")
    return await page.locator("#state:visible").inner_text()


async def _apply(page: Page, kind: str, value: str | int) -> None:
    if kind == "text":
        await page.locator("#answer").fill(str(value))
    elif kind == "choice":
        await page.locator(f'button[value="{value}"]').click()
    elif kind == "slider":
        slider = page.locator("#answer")
        await slider.press("Home")
        for _ in range(int(value)):
            await slider.press("ArrowRight")
    elif kind == "rotation":
        for _ in range(int(value)):
            await page.locator("#turn").click()
    else:
        raise ValueError("unsupported control")
    await page.locator("#check").click()


async def practice(kind: str, vision: Vision, *, authorized: bool = False) -> Result:
    if authorized is not True:
        return Result("denied", 0, "explicit permission required")
    if kind not in CARDS:
        return Result("handoff", 0, "unsupported fixture")

    async def serve(route: Route) -> None:
        request = route.request
        if request.url == URL and request.method == "GET" and request.is_navigation_request():
            await route.fulfill(content_type="text/html", body=card(kind))
        else:
            await route.abort()

    attempts = 0
    try:
        async with asyncio.timeout(60), async_playwright() as driver:
            browser = await driver.chromium.launch(timeout=15000)
            try:
                context = await browser.new_context(service_workers="block", accept_downloads=False)
                await context.route("**/*", serve)
                page = await context.new_page()
                page.set_default_timeout(2500)
                for _ in range(3):
                    # Reset every control, including the relative rotation, on a retry.
                    await page.goto(URL)
                    if await observe(page) != "ready":
                        return Result("handoff", attempts, "unexpected initial state")
                    png = await page.screenshot()
                    proposal = await asyncio.wait_for(vision.propose(kind, png), 12)
                    value = validate(kind, proposal)
                    if await observe(page) != "ready":
                        return Result("handoff", attempts, "card changed")
                    attempts += 1
                    await _apply(page, kind, value)
                    state = await observe(page)
                    if state == "confirmed" and await page.locator("#check").is_disabled():
                        return Result("verified", attempts, "practice card accepted")
                    if state != "retry":
                        return Result("handoff", attempts, "ambiguous outcome")
                return Result("handoff", attempts, "attempt limit reached")
            finally:
                await browser.close()
    except Exception as error:
        return Result("handoff", attempts, type(error).__name__)
