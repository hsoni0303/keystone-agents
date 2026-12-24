"""Pages that have to be looked at: a scan or a photo, and a table drawn without rules, which the file's text shows as
words in a row. Each is drawn and written out by a model that sees. What it writes about a page that also has text is
held against that text: a table with a figure the page doesn't have is left out, and said."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import NamedTuple

from keystone.core.units import is_number
from keystone.documents.config import PictureConfig, ReadLimits
from keystone.documents.markdown import read_markdown
from keystone.documents.model import Document, Passage, Table, page_list
from keystone.documents.tabular import CELL
from keystone.documents.worker import draw_pages

log = logging.getLogger("keystone.documents")

See = Callable[[bytes, str], Awaitable[str]]
"""Writes out one page: (its JPEG, for whom) -> Markdown."""


class _Seen(NamedTuple):
    passages: list[Passage]
    tables: list[Table]


async def _look(path: Path, pages: list[int], see: See, who: str, config: PictureConfig, limits: ReadLimits
                ) -> dict[int, _Seen]:
    """What each page shows; a page that failed or wasn't reached in time is missing."""
    until = time.monotonic() + config.seconds
    places = asyncio.Semaphore(config.parallel)
    found: dict[int, _Seen] = {}

    async def one(page: int) -> None:
        async with places:
            if time.monotonic() > until:
                return
            try:
                image = (await draw_pages(path, [page], config.dpi, limits))[page]
                found[page] = _Seen(*read_markdown(await see(image, who), page, limits))
            except Exception as exc:  # one page less, whatever kept the model from it
                log.warning("page %s of %s could not be looked at: %s: %s", page, path.name, type(exc).__name__, exc)

    await asyncio.gather(*(one(p) for p in pages))
    return found


def _figures(table: Table) -> set[float]:
    return {abs(float(v)) for row in table.rows for v in row.values() if is_number(v)}


def _said_on(page: int, document: Document) -> set[float]:
    """The figures in the page's own text, outside its ruled tables."""
    words = (w.strip("()") for p in document.passages if p.page == page for w in p.text.split())
    return {float(m["number"].replace(",", "")) for w in words if (m := CELL.fullmatch(w))}


def _checked(seen: _Seen, page: int, document: Document) -> tuple[list[Table], bool]:
    """The tables a page with text holds without rules, and whether one was left out because a figure in it is not on
    the page. One that shares no figure with the text is a ruled table, which was read exactly."""
    said, kept, wrong = _said_on(page, document), [], False
    for table in seen.tables:
        figures = _figures(table)
        if figures and figures <= said:
            kept.append(table)
        elif figures & said:
            wrong = True
    return kept, wrong


async def look_at_pages(path: Path, document: Document, see: See | None, who: str, config: PictureConfig,
                        limits: ReadLimits) -> Document:
    """The document with its pictures read, and notes on which pages were and which weren't, and on what its tables
    lack."""
    wanted = [*document.scans, *document.unruled][:config.max_pages] if see is not None else []
    found = await _look(path, wanted, see, who, config, limits) if see is not None and wanted else {}
    passages, tables, notes = list(document.passages), list(document.tables), list(document.notes)
    read = [p for p in document.scans if p in found and (found[p].passages or found[p].tables)]
    for page in read:
        passages += found[page].passages
        tables += found[page].tables
    unsure, laid = [], []
    for page in (p for p in document.unruled if p in found):
        kept, wrong = _checked(found[page], page, document)
        tables += kept
        laid += [page] if kept else []
        unsure += [page] if wrong else []
    if read:
        notes.append(f"page {page_list(read)}: read from a picture, so a figure that matters is worth a look at the "
                     "file")
    if left := [p for p in document.scans if p not in read]:
        notes.append(f"no text on page {page_list(left)} (a scan or a picture): not read")
    if unsure:
        notes.append(f"a table on page {page_list(unsure)} could not be read for certain: it is held only as text")
    tables.sort(key=lambda t: t.page or 0)
    notes += [f"{table.place(number)}: {left}" for number, table in enumerate(tables, 1) for left in table.left_out()]
    return document.model_copy(update={
        "passages": sorted(passages, key=lambda p: p.page or 0), "tables": tables,
        "notes": notes, "scans": left, "unruled": [p for p in document.unruled if p not in laid]})
