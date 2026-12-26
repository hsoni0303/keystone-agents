"""Holding tool results (G1): data a tool returns is held in the run's result store under a stable id, and the model
gets a view with every figure as the reference to write. Any area that makes data tools holds through these."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Iterable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langgraph.types import Command

from keystone.core.display import Display, as_moment
from keystone.core.fencing import fence, is_fenced, without_hidden
from keystone.core.ids import kind as result_kind
from keystone.core.pack import with_empty
from keystone.core.periods import periods_of
from keystone.core.references import find_result
from keystone.core.results import ListInfo, Result
from keystone.core.run import RunContext
from keystone.core.sources import outside_sources
from keystone.core.tooling import meta_of
from keystone.core.units import is_number
from keystone.core.views import SMALL_ROWS, DataToModel, as_text, model_view

NOT_DONE = "not_done"
WHERE_CHARS = 80
TEXT_NOTE = ("(Held as ID. To give a number from it, write it exactly as it stands there, with its source in brackets "
             "in the same sentence: 12 orders ({ID.from}).)")
LIST_TOTAL_KEYS = ("total", "total_count", "count_total", "total_rows")


def list_infos(value: Any, measures: Collection[str] = ()) -> dict[str, ListInfo]:
    """Lists in a tool's output and whether they are whole: a sibling `total` (or `truncated`) tells, unless that key
    is one of `measures` (a field with a unit, such as a money total). With `ranked_by` beside it ("-loans": the most
    first) the tool gives the first rows of a whole list on purpose."""
    infos: dict[str, ListInfo] = {}
    if not isinstance(value, dict):
        return infos
    ranked_by = value.get("ranked_by")
    total = next((value[k] for k in LIST_TOTAL_KEYS if k not in measures and isinstance(value.get(k), int)), None)
    truncated = bool(value.get("truncated") or value.get("has_more"))
    for key, item in value.items():
        if isinstance(item, list):
            rows = None if total is None or _adds_up(item, total) else total
            first = ranked_by if isinstance(ranked_by, str) and rows is not None and rows > len(item) else None
            infos[key] = ListInfo(returned=len(item), total=rows, truncated=truncated, first=first)
    return infos


def _adds_up(rows: list[Any], total: int) -> bool:
    """Whether a total is what a column of the rows adds up to, and not how many rows there are."""
    columns = {key for row in rows if isinstance(row, dict) for key, v in row.items() if is_number(v)}
    return total != len(rows) and any(
        math.isclose(math.fsum(row[key] for row in rows if isinstance(row, dict) and is_number(row.get(key))), total)
        for key in columns)


def cut_note(name: str, info: ListInfo) -> str:
    return f"'{name}' is cut: {info.returned} of {info.total or 'more'} rows came back"


def hold(ctx: RunContext, value: Any, *, kind: str = "tool", source: str | None = None,
         args: dict[str, Any] | None = None, units: dict[str, str] | None = None,
         meanings: dict[str, str] | None = None, lists: dict[str, ListInfo] | None = None,
         caveats: list[str] | None = None, fresh_at: datetime | None = None, verified: bool | None = None,
         derived_from: Iterable[str] = (), outside: bool = False, by_code: bool = False, as_of: str | None = None,
         origin: str | None = None) -> Result:
    """Hold `value` in the run's result store, read by the pack's data rules; units and meanings default to its data
    dictionary.
    `derived_from` names the references it was made from: what comes from outside content stays outside content.
    `outside` says the value itself is outside content though its kind isn't, `by_code` that code a model wrote made it,
    `as_of` which field holds the time its
    figures are from, `origin` who published them."""
    sources = [found[0] for ref in derived_from if (found := find_result(ref, ctx.results)) is not None]
    from_outside = outside or any(s.outside for s in sources)
    if from_outside or result_kind(kind).outside:
        value = without_hidden(value)
    pack = ctx.pack
    dictionary = pack.dictionary if pack is not None else None
    value, ruled, empty = pack.data_rules.prepare(value) if pack is not None and not sources else (value, {}, {})
    found_units = {**ruled, **(dictionary.units_for(source) if dictionary and source else {}), **(units or {})}
    found_units = {field: ctx.display.currency.settled(unit) for field, unit in found_units.items()}
    found_meanings = {**(dictionary.meanings_for(source) if dictionary and source else {}), **(meanings or {})}
    found_meanings |= {field: with_empty(found_meanings.get(field), means) for field, means in empty.items()}
    measures = {k for k, unit in found_units.items() if unit != "count"}
    found_lists = lists if lists is not None else list_infos(value, measures)
    notes = list(caveats or [])
    for name, info in found_lists.items():
        if not info.complete and info.first is None:
            notes.append(cut_note(name, info))
    periods = periods_of(dictionary.tools.get(source) if dictionary and source else None, value, args or {}, fresh_at,
                         ctx.display)
    read = [s.measured_at for s in sources if s.measured_at is not None]
    when = {"measured_at": min(read, default=None)} if sources or kind == "calculation" else {}
    if as_of is not None and (said := _moment_at(value, as_of.split("."), ctx.display)) is not None:
        when = {"measured_at": said}
    return ctx.results.add(kind, value, **when, source=source, origin=origin, args=dict(args or {}), units=found_units,
                           periods=periods, meanings=found_meanings, lists=found_lists, caveats=notes,
                           fresh_at=fresh_at, verified=verified, from_outside=from_outside,
                           from_code=by_code or any(not s.is_source for s in sources))


def _moment_at(value: Any, path: list[str], display: Display) -> datetime | None:
    """The time a field says, the oldest where it stands in several rows. A day counts from its first moment."""
    if isinstance(value, list):
        return min((at for item in value if (at := _moment_at(item, path, display)) is not None), default=None)
    if path:
        return _moment_at(value.get(path[0]), path[1:], display) if isinstance(value, dict) else None
    if (said := as_moment(value)) is None:
        return None
    at = said if isinstance(said, datetime) else datetime(said.year, said.month, said.day)
    return at if at.tzinfo is not None else at.replace(tzinfo=ZoneInfo(display.timezone))


def heard(ctx: RunContext, source: str, where: str, text: str = "") -> None:
    """Remember that the model was shown words from outside that nothing else holds: a picture of a screen, an error.
    What a run holds is how approvals and standing rules know what it has read."""
    if where not in outside_sources(ctx):
        hold(ctx, {"text": text, "from": where}, kind="text", source=source, lists={})


Shown = tuple[str, dict[str, Any]]
"""What a tool gives back: the text the model reads, and what goes with it."""


def view_of(ctx: RunContext, result: Result, note: str = "") -> Shown:
    """The model's view of a held result, with a `note` on how it was made, and the artifact naming it (for stubs and
    set-aside)."""
    spec = ctx.service("spec")
    mode: DataToModel = "rows" if getattr(getattr(spec, "guarantees", None), "data_to_model", "") == "rows" \
        else "summary"
    small = int(ctx.service("small_list_rows", SMALL_ROWS))
    view = model_view(result, ctx.display, mode=mode, small=small)
    if note:
        view["note"] = note
    return fence_outside(as_text(view), result), {"result_ids": [result.id]}


def fence_outside(text: str, result: Result) -> str:
    """`text` made from a held result, fenced when that result holds outside content (G13)."""
    return fence(text, result.source or result.kind, result.kind) if result.outside else text


def refused(text: str) -> Shown:
    """A data tool's refusal, in the (content, artifact) shape its successes have. `was_refused` knows it by its
    artifact."""
    return text.strip(), {NOT_DONE: True}


def answers_in(output: Any) -> list[ToolMessage]:
    """The messages in what a tool came back with."""
    told = [output]
    if isinstance(output, Command):
        told = list(output.update.get("messages") or []) if isinstance(output.update, dict) else []
    return [m for m in told if isinstance(m, ToolMessage)]


def was_refused(output: Any) -> bool:
    """Whether what a tool answered is that it did not do it."""
    return any(m.status == "error" or (isinstance(m.artifact, dict) and NOT_DONE in m.artifact)
               for m in answers_in(output))


def _value(content: Any) -> Any:
    if isinstance(content, dict | list):
        return content
    if isinstance(content, str):
        text = content.strip()
        if text[:1] in "{[":
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return None
    return None


def _held_text(ctx: RunContext, tool: BaseTool, args: dict[str, Any], message: ToolMessage, text: str) -> ToolMessage:
    """A plain-text answer as it is, fenced, and held: it can say anything, so the run has read text from outside. The
    model is told of it when there are figures in it, so they can be quoted with where they come from."""
    shown = text if is_fenced(text) else fence(text, tool.name, "tool")
    if meta_of(tool).returns == "report" or not text.strip():
        return message.model_copy(update={"content": shown})
    first = next((" ".join(v.split()) for v in args.values() if isinstance(v, str) and v.strip()), "")
    name = meta_of(tool).origin or tool.name.replace("_", " ").capitalize()  # a reader sees it as the source
    where = f"{name}: {first[:WHERE_CHARS]}{'…' if len(first) > WHERE_CHARS else ''}" if first else name
    result = hold(ctx, {"text": text, "from": where}, kind="text", source=tool.name, args=args)
    ctx.emit("results.held", result_id=result.id, kind=result.kind, source=tool.name)
    note = f"\n{TEXT_NOTE.replace('ID', result.id)}" if re.search(r"\d", text) else ""
    return message.model_copy(update={"content": f"{shown}{note}", "artifact": {
        **(message.artifact if isinstance(message.artifact, dict) else {}), "result_ids": [result.id]}})


def captured(ctx: RunContext, tool: BaseTool, args: dict[str, Any], message: ToolMessage) -> ToolMessage:
    """A tool's message with its data held and the view in its place; text is fenced as data (G13). Keystone's own
    data tools hold for themselves, and their message is returned as it is."""
    meta, artifact = meta_of(tool), message.artifact if isinstance(message.artifact, dict) else {}
    if meta.kind == "keystone" or meta.holds or artifact.get("result_ids") or message.status == "error":
        return message
    value, text = _value(message.content), ""
    if value is None:
        if meta.kind == "action" and not meta.outside:
            return message
        text = message.text
        if not meta.outside:
            return _held_text(ctx, tool, args, message, text)
        value = {"text": text}
    result = hold(ctx, value, kind="tool", source=tool.name, args=args, units=meta.units, meanings=meta.meanings,
                  outside=meta.outside, as_of=meta.as_of, origin=meta.origin,
                  lists={k: ListInfo(returned=v.returned, total=v.returned) for k, v in list_infos(value).items()}
                  if meta.whole else None)
    content, held = view_of(ctx, result)
    ctx.emit("results.held", result_id=result.id, kind=result.kind, source=tool.name)
    return message.model_copy(update={"content": content, "artifact": {**artifact, **held}})
