"""`read_attachment`: a file attached to the chat, or kept where the chat stands (a binder), as text or tables. What
comes back is held (`f1`) and fenced: a file is outside content, whoever attached it (G13). A cited passage reads as the
file's name and page."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Literal

from langchain_core.tools import BaseTool

from keystone.context.ranking import BM25, ranked, words
from keystone.core.check import tool_not_installed
from keystone.core.errors import KeystoneError, NotFoundError, Problem
from keystone.core.holding import refused
from keystone.core.run import RunContext, current
from keystone.core.specs import AgentSpec
from keystone.core.tooling import Runtime, own_tool
from keystone.documents import Attachment, Attachments, Document, Passage
from keystone.documents.showing import Shown, Source, hold_tables, hold_text, pages_asked, placed
from keystone.tools.meta import register_tool

FILE_TOOLS = frozenset({"read_attachment"})
"""Tools the `files` feature switch takes away."""
FOUND_PASSAGES = 12
"""Of one file, for one question."""
SHELVES = "file_shelves"
"""The service with where else a chat reads files (`FileShelf`s), after its own."""


@dataclass(frozen=True)
class FileShelf:
    """Files in one place: those of a chat, or of what the chat stands in."""

    store: Attachments
    key: str
    where: str
    """As the agent is told: "attached to this chat"."""

    @property
    def files(self) -> list[Attachment]:
        return self.store.list(self.key)

    def document(self, file: Attachment) -> Document:
        return self.store.document(self.key, file.id)


def _shelves(ctx: RunContext) -> list[FileShelf]:
    store: Attachments | None = ctx.service("attachments")
    own = [FileShelf(store, ctx.thread_id, "attached to this chat")] if store is not None and ctx.thread_id else []
    return [*own, *(ctx.service(SHELVES) or [])]


def attached_files(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the person's question when the chat has files (a context provider)."""
    return "\n\n".join(f"Files {shelf.where} (read_attachment reads one):\n" + "\n".join(
        f"- {a.described()}" for a in files) for shelf in _shelves(ctx) if (files := shelf.files)) or None


def file_problems(agents: Mapping[str, AgentSpec]) -> list[Problem]:
    """What reading attached files still needs: the packages behind PDF and Office files (text and CSV need none)."""
    return tool_not_installed("read_attachment", agents, "files", "pdfplumber", severity="warning")


def _best(passages: Sequence[Passage], search: str) -> list[int]:
    """The places of those that say most about the words searched for, best first (BM25: a rare word tells more)."""
    ranking = BM25([words(f"{p.heading or ''} {p.text}") for p in passages])
    return ranked(ranking.scores(words(search)))[:FOUND_PASSAGES]


def _chosen(document: Document, pages: str | None, search: str | None) -> Document:
    """The part of the file asked for; refused, saying what there is, when that part is empty."""
    asked = pages_asked(pages) if pages else None
    passages = [p for p in document.passages if asked is None or p.page in asked]
    tables = [t for t in document.tables if asked is None or t.page in asked]
    if search:
        passages = [passages[i] for i in _best(passages, search)]
        if not passages:
            raise KeystoneError(f"no passage has the words '{search}'", fix="try other words, or leave search out")
    if asked is not None and not passages and not tables:
        raise KeystoneError(f"nothing was read from page {pages}",
                            fix=f"it has {document.pages or 'no numbered'} pages")
    return document.model_copy(update={"passages": passages, "tables": tables})


def _found(shelves: Sequence[FileShelf], wanted: str) -> tuple[FileShelf, Attachment]:
    """A file by its id or name, on the first shelf that has it."""
    for shelf in shelves:
        with suppress(NotFoundError):
            return shelf, shelf.store.find(shelf.key, wanted)
    there = ", ".join(f"{a.id} ({a.name})" for shelf in shelves for a in shelf.files)
    raise NotFoundError(f"no attached file '{wanted}'", fix=f"attached: {there or 'none'}")


def _search_all(shelves: Sequence[FileShelf], search: str) -> list[tuple[Attachment, Passage, list[int]]]:
    """The passages of all files there are that say most about these words, each with its file and that
    file's pages with pictures."""
    read = [(file, shelf.document(file)) for shelf in shelves for file in shelf.files]
    there = [(file, passage, document.pictures) for file, document in read for passage in document.passages]
    found = [there[i] for i in _best([passage for _, passage, _ in there], search)]
    if not found:
        raise KeystoneError(f"no passage of a file has the words '{search}'", fix="try other words, or name a file")
    return found


@register_tool("read_attachment")
def read_attachment_tool() -> BaseTool:
    async def read_attachment(runtime: Runtime, file: str | None = None, show: Literal["text", "tables"] = "text",
                              pages: str | None = None, search: str | None = None) -> Shown:
        """Read a file attached to this chat, by its id (file1) or name: its text, or its tables (`show`: tables) as
        lists you can query. `pages` keeps to some pages ('3' or '3-5'), `search` to the passages with those words.
        With `search` and no `file`, the passages of all files are searched."""
        ctx = current(runtime)
        shelves = _shelves(ctx)
        if not shelves:
            return refused("No files can be attached here.")
        try:
            if file is None and search:
                hits = await asyncio.to_thread(_search_all, shelves, search)
                source = Source(kind="file", tool="read_attachment", what="file", named="file", has_pages=True,
                                args={"search": search}, show_chars=shelves[0].store.config.show_chars)
                return hold_text(ctx, source, {},
                                 [{"file": f.name, **p.model_dump(exclude_none=True)} for f, p, _ in hits],
                                 [placed(p.text, p.page, p.heading, document=f.name, pictures=seen)
                                  for f, p, seen in hits])
            if file is None:
                raise KeystoneError("no file is named", fix="name one, or give the words to `search` all of them for")
            shelf, about = _found(shelves, file)
            document = await asyncio.to_thread(shelf.document, about)
            found = _chosen(document, pages, search)
        except KeystoneError as exc:
            return refused(f"Can't read that: {exc.advice}")
        source = Source(kind="file", tool="read_attachment", what="file", named="file", caveats=document.notes,
                        has_pages=document.pages is not None,
                        args={k: v for k, v in (("file", about.id), ("show", show), ("pages", pages),
                                                ("search", search)) if v}, show_chars=shelf.store.config.show_chars)
        if show == "tables" and found.tables:
            return hold_tables(ctx, source, {"file": about.name}, found.tables)
        if show == "text" and found.passages:
            return hold_text(ctx, source, {"file": about.name},
                             [p.model_dump(exclude_none=True) for p in found.passages],
                             [placed(p.text, p.page, p.heading, pictures=found.pictures) for p in found.passages])
        other = f"It has {len(found.tables)} tables: ask with show='tables'." if show == "text" and found.tables else \
            f"It has {len(found.passages)} passages of text: ask with show='text'." if found.passages else ""
        return refused(f"There is no {show} in {about.name}. {other}")

    return own_tool(read_attachment, holds=True)
