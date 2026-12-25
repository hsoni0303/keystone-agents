"""`read_document`: reading on in a document of a collection, by its pages or around a passage that was found. A search
gives single passages; the exception to a rule may stand in the next one."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from langchain_core.tools import BaseTool
from pydantic import Field, create_model

from keystone.core.errors import KeystoneError
from keystone.core.holding import refused
from keystone.core.references import bare, resolve
from keystone.core.results import Results
from keystone.core.run import current
from keystone.core.tooling import Runtime, own_tool
from keystone.documents.showing import Shown, Source, hold_tables, hold_text, pages_asked, placed
from keystone.rag.collection import Beside, Part
from keystone.rag.knowledge import Knowledge

NAME = "read_document"


def readable(knowledge: Knowledge, names: Sequence[str] | None = None) -> tuple[str, ...]:
    """The collections (of these; default: all) whose documents may be opened."""
    return tuple(name for name in names or knowledge if name in knowledge.config and knowledge.config[name].can_open)


def _named(around: str, results: Results) -> tuple[str | None, str, Beside]:
    """The collection, the document and the place of what a reference names: a passage, or a table that was found."""
    found = resolve(bare(around), results)
    if found is None or not isinstance(found.result.value, dict):
        raise KeystoneError(f"'{around}' names nothing you hold", fix="name a passage found, e.g. {s1.passages[0]}")
    held: dict[str, Any] = found.result.value
    match found.path:
        case ("passages", int(at), *_):
            passage = held["passages"][at]
            place = {**held, **(passage if isinstance(passage, dict) else {})}
        case ("passages",):
            raise KeystoneError(f"'{around}' is several passages", fix="name one of them, e.g. {s1.passages[0]}")
        case _:
            place = held
    if not isinstance(place.get("file"), str):
        raise KeystoneError(f"'{around}' is not from a document", fix="name a passage that search_docs found")
    return held.get("collection"), place["file"], Beside(place.get("text"), place.get("page"))


def _shown(ctx: Any, name: str, part: Part, args: dict[str, str], show: str, show_chars: int) -> Shown:
    source = Source(kind="passage", tool=NAME, what="document", named="file", show_chars=show_chars, has_pages=True,
                    args={"collection": name, "document": part.of.name, **args}, caveats=part.of.notes,
                    read_at=part.of.read_at)
    about = {"collection": name, "file": part.of.name}
    if show == "tables" and part.tables:
        return hold_tables(ctx, source, about, part.tables)
    if show == "text" and part.passages:
        text, held = hold_text(ctx, source, about, [p.model_dump(exclude_none=True) for p in part.passages],
                               [placed(p.text, p.page, p.heading, pictures=part.of.pictures)
                                for p in part.passages])
        there = f"\nThere are {len(part.tables)} tables there too: ask with show='tables'." if part.tables else ""
        return text + there, held
    other = f"There are {len(part.tables)} tables: ask with show='tables'." if part.tables else \
        f"There are {len(part.passages)} passages of text: ask with show='text'." if part.passages else ""
    return refused(f"There is no {show} at that place in {part.of.name}. {other}")


def read_document_tool(knowledge: Knowledge, names: Sequence[str] | None = None) -> BaseTool:
    """The tool over those of these collections whose documents may be opened. Who may read which is asked each time."""
    offered = readable(knowledge, names)
    fields: dict[str, Any] = {
        "around": (str | None, Field(default=None, description="a passage you hold, e.g. {s1.passages[0]}: gives it "
                                                               "with what stands before and after it")),
        "document": (str | None, Field(default=None, description="the document's name, as search_docs gives it; not "
                                                                 "needed with `around`")),
        "pages": (str | None, Field(default=None, description="'3' or '3-5'; without it, from the start")),
        "show": (Literal["text", "tables"], Field(default="text", description="its text, or its tables as lists"))}
    if len(offered) > 1:
        which: Any = Literal[offered] | None
        fields["collection"] = (which, Field(default=None, description="where the document is; not needed with "
                                                                       "`around`"))
    args = create_model("ReadDocument", **fields)

    async def read_document(runtime: Runtime, around: str | None = None, document: str | None = None,
                            pages: str | None = None, show: Literal["text", "tables"] = "text",
                            collection: str | None = None) -> Shown:
        ctx = current(runtime)
        try:
            beside = None
            if around:
                held_in, document, beside = _named(around, ctx.results)
                collection = held_in or collection
            if not document:
                raise KeystoneError("no document is named", fix="name one, or a passage you hold in `around`")
            if collection is None and len(offered) > 1:
                raise KeystoneError("it is not said where the document is", fix=f"collection: {' or '.join(offered)}")
            name = collection or offered[0]
            if name not in offered:
                raise KeystoneError(f"the documents of '{name}' can't be opened here")
            part = await knowledge.collection(name).read(document, ctx.principal, beside=beside,
                                                         pages=pages_asked(pages) if pages and not beside else None)
        except KeystoneError as exc:
            return refused(f"Can't read that: {exc.advice}")
        asked = {k: v for k, v in (("around", around), ("pages", pages), ("show", show)) if v}
        return _shown(ctx, name, part, asked, show, knowledge.config[name].show_chars)

    return own_tool(read_document, schema=args, holds=True, description=(
        "Read on in a document that search_docs found: what stands around a passage, or some of its pages. Use it when "
        "a passage points elsewhere, starts or ends in the middle of a rule, or may have an exception or a condition "
        "next to it, and when the question is about a whole section."))
