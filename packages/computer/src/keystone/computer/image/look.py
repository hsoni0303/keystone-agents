"""Opens pages nobody vouches for and uses what is on them, in a container that has nothing else and no network. Reads
`{"pages": [html, …]}` and prints in its last line what came of each:
`{"errors": [{message, line}], "lines": [text], "ticks": n}`."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright

LONGEST_S = 20
MOST_USED = 12
REST_MS = 60
FOUND = "select, input, button, [role=button], textarea, summary, th"
LINES = """() => [...document.body.innerText.split(/[\\n\\t]/), ...[...document.querySelectorAll('svg text')].map(
  (t) => t.textContent)].map((t) => t.trim()).filter(Boolean)"""
TICKS = "() => document.querySelectorAll('input[type=checkbox], [role=checkbox]').length"
SET = """(field, value) => { field.value = value; for (const kind of ['input', 'change']) {
  field.dispatchEvent(new Event(kind, {bubbles: true})); } }"""


async def values(field: Any, tag: str, kind: str) -> list[str]:
    """What is entered into a field, one after the other; the last one puts it back as it was."""
    if tag == "select":
        there = await field.evaluate("f => [...f.options].map(o => o.value)")
        return [*there[1:4], *there[:1]]
    before = await field.input_value()
    if kind == "range":
        return [str(await field.evaluate(f"f => f.{end}")) for end in ("min", "max")] + [before]
    return [{"number": "1", "date": "2026-01-01", "month": "2026-01", "color": "#aa0000"}.get(kind, "a"), before]


async def use(frame: Any, lines: dict[str, None]) -> None:
    async def read() -> None:
        await asyncio.sleep(REST_MS / 1000)
        lines.update(dict.fromkeys(await frame.evaluate(LINES)))

    await read()
    for part in (await frame.query_selector_all(FOUND))[:MOST_USED]:
        with suppress(Exception):  # one that was drawn anew meanwhile
            tag, kind = await part.evaluate("p => [p.tagName.toLowerCase(), p.type || '']")
            if tag in ("select", "textarea") or (tag == "input" and kind not in ("checkbox", "radio", "button")):
                for value in await values(part, tag, kind):
                    await part.evaluate(SET, value)
                    await read()
            else:
                await part.click(timeout=500)
                await read()


async def look(browser: Any, address: str) -> dict[str, Any]:
    """What came of one page. It is opened as a file: what is loaded with `set_content` has another policy."""
    page = await browser.new_page(viewport={"width": 1000, "height": 800})
    errors: list[dict[str, Any]] = []
    lines: dict[str, None] = {}
    ticks = 0

    def fails(message: str, stack: str = "") -> None:
        line = re.search(r"about:srcdoc:(\d+)", stack)
        found = {"message": message.strip(), "line": int(line[1]) if line else None}
        if found not in errors:
            errors.append(found)

    page.on("pageerror", lambda e: fails(e.message, e.stack or ""))
    page.on("console", lambda m: fails(m.text) if m.type == "error" else None)

    async def opened() -> None:
        nonlocal ticks
        await page.goto(address)
        await use(page.frames[1], lines)
        ticks = await page.frames[1].evaluate(TICKS)

    try:
        await asyncio.wait_for(opened(), LONGEST_S)
    except TimeoutError:
        fails(f"it did not come to rest in {LONGEST_S} seconds")
    except Exception as exc:
        fails(str(exc).splitlines()[0])
    return {"errors": errors, "lines": list(lines), "ticks": ticks}


async def main(pages: list[str]) -> None:
    files = [Path.home() / f"{n}.html" for n in range(len(pages))]
    for file, html in zip(files, pages, strict=True):
        file.write_text(html, "utf-8")
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="chromium")
        seen = await asyncio.gather(*(look(browser, file.as_uri()) for file in files))
        sys.stdout.write(f"\n{json.dumps(seen)}\n")
        sys.stdout.flush()
        os._exit(0)  # a page that never rests would keep the browser from closing


asyncio.run(main(json.loads(sys.stdin.buffer.read())["pages"]))
