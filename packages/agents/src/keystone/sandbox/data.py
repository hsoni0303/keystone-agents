"""`fetch`: rows the code asks for while it runs. The host gets them, as the person who asks, from the data tools the
calling agent has itself, and only from those it may use without asking anyone. Every page is read here, so whether a
list is whole never depends on the code. What was read is held, as if the agent had called the tool."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.prebuilt import ToolNode

from keystone.core.errors import KeystoneError
from keystone.core.holding import captured, cut_note
from keystone.core.pack import Dictionary
from keystone.core.references import (
    Resolved,
    is_whole,
    list_info,
    list_meanings,
    list_units,
    resolve,
    unresolved_reason,
)
from keystone.core.results import ListInfo, Result
from keystone.core.run import RunContext
from keystone.core.tooling import META_KEY, meta_of
from keystone.sandbox.session import Input

OFFSETS = ("offset", "skip", "start_index")
PAGES = ("page", "page_number")
CURSORS = {"cursor": ("next_cursor", "nextCursor", "cursor"),
           "page_token": ("next_page_token", "nextPageToken", "page_token")}
PAGING = frozenset({*OFFSETS, *PAGES, *CURSORS})
ABOUT_CHARS = 300


def may_fetch(tool: BaseTool, approval: Iterable[str]) -> bool:
    """Whether code may read from this tool: it says it only reads data, and nobody has to approve it."""
    if META_KEY not in (tool.metadata or {}):
        return False
    meta = meta_of(tool)
    return (meta.kind in ("view", "rows", "master") and meta.risk == "read" and meta.approval == "none"
            and tool.name not in approval)


def _arguments(tool: BaseTool) -> tuple[dict[str, Any], list[str]]:
    """The arguments a model may give, each with its schema, and which it must."""
    schema = convert_to_openai_tool(tool)["function"].get("parameters") or {}
    return schema.get("properties") or {}, schema.get("required") or []


def _signature(tool: BaseTool, dictionary: Dictionary | None = None) -> str:
    """How a tool is fetched from, what it is for, and what the columns it returns mean."""
    takes, required = _arguments(tool)
    given = [f"{name}{'' if name in required else '=None'}" for name in takes if name not in PAGING]
    about = " ".join((tool.description or "").split())[:ABOUT_CHARS]
    entry = dictionary.meanings_for(tool.name) if dictionary else {}
    means = "".join(f"\n    {field}: {meaning}" for field, meaning in {**meta_of(tool).meanings, **entry}.items())
    return f'- fetch({", ".join([json.dumps(tool.name), *given])}): {about}{means}'


def input_from(ref: str, ctx: RunContext) -> Input:
    """A held list, or a figure or group of figures as one row."""
    found = resolve(ref, ctx.results)
    if found is None:
        raise KeystoneError(unresolved_reason(ref, ctx.results))
    found = only_list(found)
    value = found.value
    many = value if isinstance(value, list) else [value]
    if any(isinstance(row, dict) for row in many):
        rows = [dict(row) for row in many if isinstance(row, dict)]
        columns = dict.fromkeys(c for r in rows for c in r)
        units, meanings = list_units(found, columns), list_meanings(found, columns)
    else:
        name = next((k for k in reversed(found.path) if isinstance(k, str)), "value")
        rows = [{name: item} for item in many]
        units = {name: found.unit} if found.unit else {}
        meanings = {name: found.meaning} if found.meaning else {}
    return Input(rows=rows, ref=f"{{{found.ref}}}", source=found.result.source or "an earlier step", units=units,
                 meanings=meanings, complete=is_whole(found), outside=found.result.outside,
                 doubted=found.result.verified is False)


def only_list(found: Resolved) -> Resolved:
    """A group with one list in it, such as a whole result, names that list."""
    if not isinstance(found.value, dict):
        return found
    lists = [k for k, v in found.value.items() if isinstance(v, list)]
    if len(lists) != 1:
        return found
    key = lists[0]
    return Resolved(ref=f"{found.ref}.{key}", value=found.value[key], unit=None, result=found.result,
                    path=[*found.path, key])


class AgentData:
    """The data tools of the agent that asked for the task, called for its code. The same call is made once a task, so
    work that is done again reads the same rows."""

    def __init__(self, ctx: RunContext, runtime: Any, most_pages: int) -> None:
        approval = getattr(ctx.service("spec"), "approval", None) or ()
        self.ctx = ctx
        self.runtime = runtime
        self.most_pages = most_pages
        self.tools = {t.name: t for t in getattr(runtime, "tools", None) or [] if may_fetch(t, approval)}
        self._read: dict[str, Input] = {}

    def listing(self) -> str:
        pack = self.ctx.pack
        return "\n".join(_signature(tool, pack.dictionary if pack else None) for tool in self.tools.values())

    async def __call__(self, name: str, arguments: dict[str, Any]) -> Input:
        tool = self.tools.get(name)
        if tool is None:
            raise KeystoneError(f"no data tool '{name}' can be fetched from",
                                fix=f"there are: {', '.join(self.tools) or 'none'}")
        if own := [a for a in arguments if a in PAGING]:
            raise KeystoneError(f"fetch reads every page itself: leave out {', '.join(own)}")
        key = json.dumps([name, arguments], sort_keys=True, default=str)
        if key not in self._read:
            result = await self._whole(tool, arguments)
            self._read[key] = input_from(result.id, self.ctx)
        return self._read[key]

    async def _whole(self, tool: BaseTool, arguments: dict[str, Any]) -> Result:
        """Read page after page into the first one's result, until the source has no more."""
        first = await self._call(tool, arguments)
        found = self._list(first)
        info = list_info(found) if found.is_list else None
        if info is None or info.complete:
            return first
        rows, last = list(found.value), first
        for number in range(1, self.most_pages):
            onward = _onward(tool, last, len(rows), number)
            if onward is None or info.complete:
                break
            last = await self._call(tool, {**arguments, **onward})
            self.ctx.results.store.drop(self.ctx.results.full(last.id))
            page = self._list(last)
            if not page.is_list or not page.value or page.value == rows[-len(page.value):]:
                break
            rows += page.value
            more = list_info(page) or info
            info = ListInfo(returned=len(rows), total=more.total, truncated=len(rows) < more.total
                            if more.total is not None else more.truncated)
        return self._as_one(first, found, rows, info)

    def _list(self, result: Result) -> Resolved:
        whole = Resolved(ref=result.id, value=result.value, unit=None, result=result, path=[])
        found = only_list(whole)
        if isinstance(found.value, dict) and any(isinstance(v, list) for v in found.value.values()):
            raise KeystoneError("it returns several lists, and fetch gives one",
                                fix="ask for a tool that returns the one you need")
        return found

    def _as_one(self, first: Result, found: Resolved, rows: list[Any], info: ListInfo) -> Result:
        name = ".".join(str(k) for k in found.path)
        value = json.loads(json.dumps(first.value, default=str))
        inside = value
        for part in found.path[:-1]:
            inside = inside[part]
        inside[found.path[-1]] = rows
        notes = [c for c in first.caveats if c != cut_note(name, first.lists[name])]
        return self.ctx.results.put(first.model_copy(update={
            "value": value, "lists": {**first.lists, name: info},
            "caveats": notes if info.complete else [*notes, cut_note(name, info)]}))

    async def _call(self, tool: BaseTool, arguments: dict[str, Any]) -> Result:
        call = {"name": tool.name, "args": arguments, "id": f"fetch_{uuid.uuid4().hex[:8]}", "type": "tool_call"}
        state = dict(self.runtime.state or {})
        asked = {**state, "messages": [*state.get("messages", []), AIMessage("", tool_calls=[call])]}
        done = await ToolNode([tool], handle_tool_errors=True).ainvoke(asked, self.runtime.config)
        if not isinstance(done, dict):  # it answered with a command to the graph
            raise KeystoneError(f"{tool.name} gives no data: it changes the run")
        (message,) = done["messages"]
        said = captured(self.ctx, tool, arguments, message) if isinstance(message, ToolMessage) else None
        ids = (said.artifact or {}).get("result_ids") if said is not None else None
        result = self.ctx.results.get(ids[0]) if ids else None
        if result is None:
            raise KeystoneError((said.text if said is not None else "")[:1000] or "it gave no data")
        return result


def _onward(tool: BaseTool, last: Result, so_far: int, number: int) -> dict[str, Any] | None:
    """The arguments that ask for the next page, in the way this tool pages; None when it can't."""
    takes, _ = _arguments(tool)
    for name in OFFSETS:
        if name in takes:
            return {name: so_far}
    for name in PAGES:
        if name in takes:
            start = takes[name].get("default")
            return {name: (start if isinstance(start, int) else 1) + number}
    for name, keys in CURSORS.items():
        after = next((v for k in keys if isinstance(last.value, dict) and (v := last.value.get(k))), None)
        if name in takes and after:
            return {name: after}
    return None
