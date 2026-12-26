"""How a held figure or list was read, so that code can read it again: the calls that made it, one after the other, with
their arguments. The same tools are called, with no model. A period that was named in words ("last week") is worked out
anew each time, and so is a date that was the day of the reading; any other date stays as it was written."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field

from keystone.agents.build import Builder
from keystone.core.check import team
from keystone.core.clock import today
from keystone.core.pack import Pack
from keystone.core.references import (
    BRACED,
    REFERENCE,
    Resolved,
    find_result,
    path_text,
    resolve,
    strings,
    unresolved_reason,
)
from keystone.core.results import InMemoryResultStore, Result
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec, GraphSpec, RemoteSpec
from keystone.core.standing import StandingError
from keystone.core.state import add_own_words
from keystone.core.tooling import meta_of, parameters_of, writes
from keystone.mcp.sessions import sessions_for
from keystone.tools import ResultCapture, ToolGuard

WORKING = frozenset({"query", "lookup", "make_list", "calculate", "period", "resolve"})
"""keystone's tools that work on held results: their arguments name them by reference."""
TODAY = "{today}"
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
MOST_STEPS = 20
LONGEST_MEANING = 60
"""What a tool says of a column names it for a person if it is no longer than this."""

Tools = Mapping[str, tuple[BaseTool, AgentSpec]]
"""The tools of a team by name, each with an agent that has it."""


def team_tools(builder: Builder, entry: str) -> Tools:
    found: dict[str, tuple[BaseTool, AgentSpec]] = {}
    for spec in team(entry, builder.agents):
        if not isinstance(spec, GraphSpec | RemoteSpec):
            for tool in builder.tools_for(spec):
                found.setdefault(tool.name, (tool, spec))
    return found


def reads_data(tool: BaseTool) -> bool:
    """Whether code may call it by itself: it gives data, and changes nothing."""
    return meta_of(tool).kind in ("view", "rows", "master") and not writes(tool)


class Step(BaseModel):
    id: str
    """What its result is called when it is read again."""
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class Recipe(BaseModel):
    steps: list[Step]
    path: list[str | int | dict[str, Any]] = Field(default_factory=list)
    """The place in the last step's result. A row is named by its key, `{column: value}`, for its number may change."""
    what: str
    """The figure in words."""
    dates: list[str] = Field(default_factory=list)
    """The dates that stay as they are."""

    def words(self) -> str:
        return f"{self.what} ({self.steps[-1].tool})"

    @property
    def identity(self) -> str:
        """The same for the same figure read in the same way, on any day. What a calculation was called is no part of
        it."""
        steps = [[s.tool, {k: v for k, v in s.args.items() if k not in ("label", "title")}] for s in self.steps]
        return json.dumps([steps, self.path], sort_keys=True, default=str, ensure_ascii=False)


def key_column(rows: Sequence[Any], pack: Pack | None = None, tool: str | None = None, path: str = "",
               units: Mapping[str, str] | None = None) -> str | None:
    """The column that tells the rows of a list apart: the pack's data dictionary says it, or it is the first one of
    text, else of whole numbers without a unit, in which no value stands twice."""
    if not rows or not all(isinstance(r, dict) for r in rows):
        return None
    entry = pack.dictionary.tools.get(tool or "") if pack is not None else None
    declared = entry.lists[path].key if entry is not None and path in entry.lists else None
    for kind in (str, int):
        for column in [declared] if declared in rows[0] else [c for c in rows[0] if c not in (units or {})]:
            values = [r.get(column) for r in rows]
            if all(isinstance(v, kind) and not isinstance(v, bool) for v in values) and len(set(values)) == len(rows):
                return column
    return None


def list_key(found: Resolved, rows: Sequence[Any], path: Sequence[Any], pack: Pack | None) -> str | None:
    units = {k.rpartition(".")[2]: u for k, u in found.result.units.items() if u != "text"}
    return key_column(rows, pack, found.result.source, ".".join(k for k in path if isinstance(k, str)), units)


def recipe_of(ref: str, ctx: RunContext, tools: Tools | None = None) -> Recipe:
    """How the held `ref` was read. With `tools`, whether those can read it again is checked. Raises `StandingError`
    when they can't."""
    found = resolve(ref, ctx.results)
    if found is None:
        raise StandingError(unresolved_reason(ref, ctx.results))
    work = Writing(ctx, tools)
    work.add(found.result)
    path, named = named_path(found, ctx.pack, needed=tools is not None)
    return Recipe(steps=work.steps, path=path, what=words_of(found, named), dates=sorted(set(work.dates)))


def named_path(found: Resolved, pack: Pack | None, *, needed: bool, in_order: bool = False) -> tuple[list[Any], str]:
    """The path with its rows named by their keys, and those keys in words. `in_order`: a row is meant by its place."""
    node: Any = found.result.value
    path, named = list[Any](), list[str]()
    for token in found.path:
        if in_order and isinstance(token, int):
            path.append(token)
            named.append(f"number {token + 1}{_order(found)}")
        elif isinstance(token, int) and isinstance(node, list):
            column = list_key(found, node, path, pack)
            if column is None and needed:
                raise StandingError("no column tells the rows of this list apart, so the same row can't be found "
                                    "again", fix="watch a figure that is not one row's, or the whole list")
            path.append({column: node[token][column]} if column else token)
            named += [str(node[token][column])] if column else []
        else:
            path.append(token)
        try:
            node = node[token]
        except (KeyError, IndexError, TypeError):  # a column's name with points in it
            node = None
    return path, ", ".join(named)


def _order(found: Resolved) -> str:
    """How the list was put in order, in words."""
    by = [f"{o['column']}, {'highest' if o.get('descending', True) else 'lowest'} first"
          for o in found.result.args.get("order_by") or []]
    return f" by {' then '.join(by)}" if by else ""


def words_of(found: Resolved, row: str) -> str:
    names = [k for k in found.path if isinstance(k, str)]
    said = (names[-1] if names and names != ["value"] else found.result.source or found.result.kind).replace("_", " ")
    meaning = found.meaning if found.meaning and len(found.meaning) <= LONGEST_MEANING else None
    return (meaning or said) + (f" of {row}" if row else "")


class Writing:
    """The steps of a recipe, being written down: what a result was made from before the result."""

    def __init__(self, ctx: RunContext, tools: Tools | None, *, most: int = MOST_STEPS) -> None:
        self.results = ctx.results
        self.most = most
        self.today = today(ctx).isoformat()
        self.tools = tools
        self.steps: list[Step] = []
        self.dates: list[str] = []
        self._names: dict[str, str] = {}
        self._ids = InMemoryResultStore()

    def add(self, result: Result) -> str:
        """The step for a held result; what it will be called."""
        if result.id in self._names:
            return self._names[result.id]
        name = result.source or result.kind
        self._replayable(name, result)
        scope = result.id.rpartition(".")[0]
        args = {k: self._arg(v, scope, works=name in WORKING) for k, v in result.args.items()
                if v is not None and not (name == "calculate" and k == "inputs")}
        new = self._names[result.id] = self._ids.new_id(result.kind)
        self.steps.append(Step(id=new, tool=name, args=args))
        if len(self.steps) > self.most:
            raise StandingError(f"it was worked out in more than {self.most} steps", fix="watch a simpler figure")
        return new

    def _replayable(self, name: str, result: Result) -> None:
        if self.tools is None:
            return
        tool = self.tools[name][0] if name in self.tools else None
        reads = tool is not None and (name in WORKING or (result.kind in ("tool", "text") and reads_data(tool)))
        if not reads:
            raise StandingError(f"it comes from {name}, which code can't call again by itself",
                                fix="watch a figure read by one of the agent's data tools, or worked out from such")

    def _arg(self, value: Any, scope: str, *, works: bool) -> Any:
        if isinstance(value, dict):
            return {k: self._arg(v, scope, works=works) for k, v in value.items()}
        if isinstance(value, list):
            return [self._arg(v, scope, works=works) for v in value]
        if not isinstance(value, str):
            return value
        if works and "{" in value:
            return BRACED.sub(lambda m: f"{{{self._ref(m.group(1), scope) or m.group(1)}}}", value)
        if works:
            return self._ref(value, scope) or value
        return self._day(value) if _DAY.fullmatch(value) else value

    def _ref(self, ref: str, scope: str) -> str | None:
        ref = ref.strip()
        found = find_result(f"{scope}.{ref}" if scope else ref, self.results)
        if found is None:
            return None
        path = path_text(found[1])
        return self.add(found[0]) + (path if not path or path.startswith("[") else f".{path}")

    def _day(self, day: str) -> str:
        """A date that a tool was given: the end of a period worked out before it, the day itself, or a date of its
        own."""
        periods = [r for rid in reversed(self.results.ids()) if (r := self.results.get(rid)) and r.kind == "period"]
        for period in periods:
            for end in ("from", "to", "ends"):
                if period.value.get(end) == day:
                    return f"{{{self.add(period)}.{end}}}"
        if day == self.today:
            return TODAY
        self.dates.append(day)
        return day


async def read_again(recipe: Recipe, ctx: RunContext, tools: Tools) -> Resolved:
    """Read it now, as the context's person. Raises `StandingError` with the reason when it can't be read."""
    ctx.store = InMemoryResultStore()
    names = await run_steps(recipe.steps, ctx, tools)
    last = recipe.steps[-1]
    return found_at(names[last.id], recipe.path, recipe.what, last.tool, ctx)


async def run_steps(steps: Sequence[Step], ctx: RunContext, tools: Tools) -> dict[str, str]:
    """Make the calls again, one after the other. Returns what each step's result is called now."""
    names: dict[str, str] = {}
    with sessions_for(ctx):
        for step in steps:
            names[step.id] = await _call(step, ctx, tools)
    return names


def found_at(ref: str, path: Sequence[Any], what: str, tool: str, ctx: RunContext) -> Resolved:
    """What stands now at a place in the held `ref`, where a row may be named by its key."""
    node = ctx.results.get(ref)
    value: Any = node.value if node is not None else None
    tokens: list[str | int] = []
    for part in path:
        token = part
        if isinstance(part, dict):
            (column, wanted), = part.items()
            rows = value if isinstance(value, list) else []
            at = next((i for i, r in enumerate(rows) if isinstance(r, dict) and r.get(column) == wanted), None)
            if at is None:
                raise StandingError(f"{what}: {wanted} is not in the list any more", fix="watch another figure")
            token = at
        tokens.append(token)
        try:
            value = value[token]
        except (KeyError, IndexError, TypeError):
            value = None
    place = path_text(tokens)
    found = resolve(ref + (place if not place or place.startswith("[") else f".{place}"), ctx.results)
    if found is None:
        raise StandingError(f"{what} is not in what {tool} returns any more",
                            fix="watch another figure")
    return found


async def _call(step: Step, ctx: RunContext, tools: Tools) -> str:
    """One tool call as an agent makes it: tried again when it fails for a moment, and its result held."""
    if step.tool not in tools:
        raise StandingError(f"the agent has no tool {step.tool} any more", fix="set the standing agent up anew")
    tool, spec = tools[step.tool]
    takes = parameters_of(tool).get("properties") or {}
    args = {k: v for k, v in step.args.items() if k in takes} if step.tool in WORKING else _filled(step.args, ctx)
    add_own_words(ctx, *strings(args))  # its person agreed to what it reads, such as the address of a page
    ctx.services |= {"spec": spec, "question": json.dumps(args, ensure_ascii=False, default=str)}
    asked = AIMessage("", tool_calls=[{"name": tool.name, "args": args, "id": f"again_{step.id}", "type": "tool_call"}])
    done = await _calling(tool).ainvoke({"messages": [asked]}, context=ctx)
    message = done["messages"][-1]
    held = message.artifact.get("result_ids") if isinstance(message.artifact, dict) else None
    if message.status == "error" or not held:
        raise StandingError(f"{step.tool} gave nothing to read: {message.text[:300]}")
    if held[0] != step.id:
        raise StandingError(f"{step.tool} doesn't answer as it did before", fix="set the standing agent up anew")
    return str(held[0])


def _calling(tool: BaseTool) -> Any:
    """A graph of one tool, with what stands around every call of an agent's."""
    guard, capture = ToolGuard(), ResultCapture()

    async def wrapped(request: ToolCallRequest, handler: Any) -> Any:
        return await guard.awrap_tool_call(request, lambda r: capture.awrap_tool_call(r, handler))

    graph = StateGraph(MessagesState, context_schema=RunContext)
    graph.add_node("tools", ToolNode([tool], awrap_tool_call=wrapped)).add_edge(START, "tools")
    return graph.compile()


def _filled(value: Any, ctx: RunContext) -> Any:
    """The dates of a data tool's arguments, as they are now."""
    if isinstance(value, dict):
        return {k: _filled(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v, ctx) for v in value]
    if value == TODAY:
        return date.isoformat(today(ctx))
    if isinstance(value, str) and REFERENCE.fullmatch(value) and (found := resolve(value, ctx.results)) is not None:
        return found.value
    return value
