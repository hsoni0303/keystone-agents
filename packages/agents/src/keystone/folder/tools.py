"""`save_data`, `save_text`, `open_file` and `list_files`: what an agent does with the person's folder. Figures get in
only from held results or from a program, never typed, and come out with where they are from."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Annotated, Any

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.core.display import figure
from keystone.core.errors import KeystoneError
from keystone.core.holding import Shown, refused, view_of
from keystone.core.references import BRACED, resolve, unresolved_reason
from keystone.core.render import render
from keystone.core.results import Result
from keystone.core.run import RunContext, current
from keystone.core.sources import outside_sources
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.documents import ENDINGS
from keystone.documents.showing import Source, hold_tables, hold_text, placed
from keystone.documents.worker import read_file
from keystone.folder.kept import FolderError, Kept, as_csv, kept_as
from keystone.verify.given import stated

if TYPE_CHECKING:
    from keystone.folder.book import Folder

DATA, TEXT = ".csv", (".md", ".txt")


def folder_tools(folder: Folder) -> list[BaseTool]:
    return [make(folder) for make in (_save_data, _save_text, _open, _list)]


def _rows(value: Any) -> list[Any]:
    """The rows of what a reference names: a list of them, the one list of a result, or its single figures."""
    if isinstance(value, dict):
        lists = [v for v in value.values() if isinstance(v, list) and v and all(isinstance(r, dict) for r in v)]
        value = lists[0] if len(lists) == 1 else [{k: v for k, v in value.items() if not isinstance(v, dict | list)}]
    rows = value if isinstance(value, list) else [{"value": value}]
    rows = [row if isinstance(row, dict) else {"value": row} for row in rows]
    if not any(rows):
        raise FolderError("there are no rows in it", fix="name one list, such as {p1.rows}")
    return rows


def _writer(ctx: RunContext) -> dict[str, Any]:
    return {"by": ctx.frame.agent, "thread": ctx.thread_id}


def _save_data(folder: Folder) -> BaseTool:
    async def save_data(
            result: Annotated[str, Field(description="the held result, or one list of it: {p1} or {p1.rows}")],
            file: Annotated[str, Field(description="its name, ending in .csv: reports/loans.csv")], runtime: Runtime
    ) -> str:
        """Write held data into a file of the person's folder, where other agents and later chats find it. It keeps its
        source, units and time, so whoever opens it with `open_file` can cite its figures."""
        ctx = current(runtime)
        try:
            found = resolve(result, ctx.results)
            if found is None:
                raise FolderError(unresolved_reason(result, ctx.results))
            if not file.strip().lower().endswith(DATA):
                raise FolderError("held data is written as .csv")
            rows, held = _rows(found.value), found.result
            data = as_csv(rows)
            kept = await asyncio.to_thread(
                folder.write, folder.owner(ctx.principal),
                kept_as(file, data, how="data", source=held.origin or held.source, as_of=held.measured_at,
                        from_code=not held.is_source, from_outside=held.outside, **_writer(ctx)), data, held)
        except KeystoneError as exc:
            return f"Not saved: {exc.advice}"
        ctx.emit("folder.saved", path=kept.path, by=kept.by, how=kept.how)
        return f"{kept.path} is in the person's folder: {len(rows)} rows, with their source and units."

    return own_tool(save_data)


def _save_text(folder: Folder) -> BaseTool:
    async def save_text(
            file: Annotated[str, Field(description="its name, ending in .md or .txt")],
            text: Annotated[str, Field(description="figures by reference: {p1.total}")], runtime: Runtime) -> str:
        """Write a text into a file of the person's folder: a draft, a list, a summary for another agent. For data use
        `save_data`."""
        ctx = current(runtime)
        try:
            if not file.strip().lower().endswith(TEXT):
                raise FolderError("a text ends in .md or .txt", fix="for data use save_data")
            stated(ctx, messages_of(runtime), BRACED.sub(" ", text))
            shown = render(text, ctx.results, ctx.display)
            if shown.unresolved:
                raise FolderError(unresolved_reason(shown.unresolved[0], ctx.results))
            data = shown.text.encode()
            kept = await asyncio.to_thread(folder.write, folder.owner(ctx.principal), kept_as(
                file, data, how="text", from_code=True, from_outside=bool(outside_sources(ctx)), **_writer(ctx)), data)
        except KeystoneError as exc:
            return f"Not saved: {exc.advice}"
        ctx.emit("folder.saved", path=kept.path, by=kept.by, how=kept.how)
        return f"{kept.path} is in the person's folder."

    return own_tool(save_text)


def _open(folder: Folder) -> BaseTool:
    async def open_file(file: str, runtime: Runtime) -> Shown:
        """Open a file of the person's folder: data as a result you can cite and work with, with where it is from; a
        text as passages."""
        ctx = current(runtime)
        try:
            owner, kept = folder.owner(ctx.principal), await folder.get(ctx.principal, file)
            held = await asyncio.to_thread(folder.result, owner, kept.path)
            if held is not None:
                return _again(ctx, kept, held)
            return await _read(folder, ctx, owner, kept)
        except KeystoneError as exc:
            return refused(f"Not opened: {exc.advice}")

    return own_tool(open_file, holds=True)


def _again(ctx: RunContext, kept: Kept, held: Result) -> Shown:
    """The result a file was made from, held in this run with all that was known of it."""
    fields = {name: getattr(held, name) for name in Result.model_fields if name not in ("id", "kind", "value")}
    result = ctx.results.add(held.kind, held.value, **fields)
    ctx.emit("results.held", result_id=result.id, kind=result.kind, source=result.source)
    when = f", as of {figure(kept.as_of.isoformat(), 'datetime', ctx.display)}" if kept.as_of else ""
    return view_of(ctx, result, note=(
        f"From the file {kept.path}, saved by {kept.by}. Its figures are from {kept.source or 'a calculation'}{when}: "
        "say so where you use them."))


async def _read(folder: Folder, ctx: RunContext, owner: str, kept: Kept) -> Shown:
    ending = f".{kept.path.rpartition('.')[2].lower()}"
    if ending not in ENDINGS:
        raise FolderError(f"{kept.path} is not a kind of file that can be read here", fix=(
            "work with it by a command, if you have a terminal" if ctx.features.terminal else None))
    found = await read_file(folder.file(ctx.principal, kept.path), ENDINGS[ending], folder.config.read)
    notes = [*found.left_out(), *(["made by a program: its figures are worked out, not from a source"]
                                  if kept.how == "program" else [])]
    source = Source(kind="file", tool="open_file", what="file", named="file", args={"file": kept.path},
                    show_chars=folder.config.show_chars, caveats=notes, has_pages=found.pages is not None,
                    by_code=kept.from_code)
    if found.tables:
        return hold_tables(ctx, source, {"file": kept.path}, found.tables)
    if not found.passages:
        raise FolderError(f"there is nothing to read in {kept.path}")
    return hold_text(ctx, source, {"file": kept.path}, [p.model_dump(exclude_none=True) for p in found.passages],
                     [placed(p.text, p.page, p.heading, pictures=found.pictures) for p in found.passages])


def _list(folder: Folder) -> BaseTool:
    async def list_files(runtime: Runtime) -> str:
        """The files in the person's folder: what each is, and who wrote it."""
        ctx = current(runtime)
        try:
            found = await folder.list(ctx.principal)
        except KeystoneError as exc:
            return f"Not listed: {exc.advice}"
        said = [f"- {k.path}: {_WHAT[k.how]}{f', from {k.source}' if k.source else ''}, by {k.by or 'the person'}, "
                f"{figure(k.at.isoformat(), 'datetime', ctx.display)}" for k in found]
        return "\n".join(said) or "The person's folder is empty."

    return own_tool(list_files)


_WHAT = {"person": "a file of the person", "data": "held data", "text": "a text", "program": "made by a program"}
