"""Reading a source whole, once, and not too hard. A list the source gives in pages is read to its end by code, since a
model that saw the first fifty rows answers for fifty; the same read asked twice in one question is made once, whoever
in the team asks; and only so many reads are under way at a source at a time."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
from typing import Any
from weakref import WeakKeyDictionary

from keystone.core.run import RunContext
from keystone.mcp.facts import Paging

View = dict[str, Any]
Ask = Callable[[dict[str, Any]], Awaitable[View]]
AT_ONCE = 4
"""Pages of one list read together."""
REPEATED = ("'{name}' came in pages and the source repeated {n} rows between them, so {n} others may be missing: "
            "totals over it may be off")


class Gate:
    """At most `most` reads under way at once, on each event loop."""

    def __init__(self, most: int) -> None:
        self.most = most
        self._slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()

    def slot(self) -> asyncio.Semaphore:
        return self._slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(self.most))


async def once(ctx: RunContext, key: str, read: Callable[[], Awaitable[View]]) -> View:
    """The view of `read`, made once per question for its `key`. A read that failed isn't kept, and one that a stopped
    step had started goes on for the others who wait for it."""
    made: dict[str, asyncio.Future[View]] = ctx.services.setdefault("reads", {})
    held = made.get(key)
    if held is None or held.get_loop() is not asyncio.get_running_loop() or held.cancelled() or (
            held.done() and held.exception() is not None):
        held = made[key] = asyncio.ensure_future(read())
    return await asyncio.shield(held)


def _is_cut(info: dict[str, Any]) -> bool:
    return bool(info.get("truncated"))


def _dump(row: Any) -> str:
    return json.dumps(row, sort_keys=True, default=str)


def _repeats(pages: Iterable[list[Any]]) -> int:
    """How many rows stand on more than one page (a source that orders by a value with ties can give a row twice and
    skip another)."""
    seen: set[str] = set()
    again = 0
    for page in pages:
        rows = {_dump(r) for r in page}
        again += len(rows & seen)
        seen |= rows
    return again


async def _pages(ask: Ask, args: dict[str, Any], paging: Paging, size: int, first: View, most_rows: int) -> list[View]:
    """The pages after `first`, until no list is cut, a page brings nothing, or `most_rows` are read."""
    views = [first]
    while len(views) * size < most_rows and any(map(_is_cut, views[-1]["lists"].values())):
        totals = [i.get("total") for i in first["lists"].values() if _is_cut(i)]
        known = -(-max(totals) // size) - len(views) if all(isinstance(t, int) for t in totals) else 1
        room = -(-most_rows // size) - len(views)
        count = max(1, min(known, AT_ONCE, room))
        found = await asyncio.gather(*(ask({**args, paging.limit: size, str(paging.offset): (len(views) + i) * size})
                                       for i in range(count)))
        for view in found:
            views.append(view)
            if not any(view["data"].get(name) for name, info in views[-2]["lists"].items() if _is_cut(info)):
                return views
    return views


def _rows(views: list[View], name: str) -> list[list[Any]]:
    """A list's rows, page by page, up to the page it ends on."""
    out = []
    for view in views:
        out.append(view["data"].get(name) or [])
        if not _is_cut(view["lists"].get(name) or {}):
            break
    return out


async def read_whole(ask: Ask, args: dict[str, Any], paging: Paging | None, most_rows: int) -> View:
    """The answer to `args` with every list whole. A call that names its own page is answered with that page."""
    if paging is None or paging.limit in args or paging.offset in args:
        return await ask(args)
    first = await ask({**args, paging.limit: paging.max})
    if paging.offset is None or not any(map(_is_cut, first["lists"].values())):
        return first
    views = await _pages(ask, args, paging, paging.max, first, most_rows)
    data, lists, notes = dict(first["data"]), dict(first["lists"]), list(first["notes"])
    other: list[View] | None = None
    for name in [n for n, info in first["lists"].items() if _is_cut(info)]:
        pages = _rows(views, name)
        rows = [r for page in pages for r in page]
        ended = not _is_cut(views[min(len(pages), len(views)) - 1]["lists"].get(name) or {})
        missing = _repeats(pages)
        if missing and ended:  # read again with the pages cut elsewhere: what was skipped at one edge isn't at another
            size = max(1, paging.max * 7 // 10)
            other = other or await _pages(ask, args, paging, size, await ask({**args, paging.limit: size}), most_rows)
            again = [r for page in _rows(other, name) for r in page]
            distinct = {_dump(r): r for r in [*rows, *again]}
            if len(distinct) == len(rows):
                rows, missing = list(distinct.values()), 0
            elif Counter(map(_dump, rows)) == Counter(map(_dump, again)):  # rows that really are alike
                missing = 0
        if missing:
            notes.append(REPEATED.format(name=name, n=missing))
        data[name] = rows
        total = lists[name].get("total")
        whole = ended and not missing and (total is None or total <= len(rows))
        lists[name] = {"returned": len(rows), "truncated": not whole, "total": len(rows) if whole else total}
    return {"data": data, "lists": lists, "notes": notes}
