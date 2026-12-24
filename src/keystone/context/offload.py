"""`Offload`: a tool result over the agent's limit is held whole in the result store and the model gets a preview.
`read_back` returns a held result whole, one part, a slice of rows or the matches of a search."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command

from keystone.context.config import OVER_TOKENS, OffloadSettings
from keystone.context.stubs import preview, result_ids
from keystone.core.fencing import OPEN
from keystone.core.holding import fence_outside
from keystone.core.references import bare, resolve
from keystone.core.results import Result, Results
from keystone.core.run import RunContext, current
from keystone.core.tokens import CHARS_PER_TOKEN, estimate
from keystone.core.tooling import Runtime


def _parsed(content: str) -> Any:
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return content


class Offload(AgentMiddleware):
    """Sets aside tool results over `over_tokens`; the model sees a preview and how to read more."""

    def __init__(self, settings: OffloadSettings | None = None, *, chars_per_token: float = CHARS_PER_TOKEN) -> None:
        super().__init__()
        self.settings = settings or OffloadSettings()
        self.ratio = chars_per_token

    def _set_aside(self, message: ToolMessage, ctx: RunContext) -> ToolMessage:
        s = self.settings
        content = message.text
        size = estimate(content, self.ratio)
        if not s.enabled or message.name in s.exclude_tools or size <= (s.over_tokens or OVER_TOKENS["worker"]):
            return message
        ids = result_ids(message)
        held = ctx.results.get(ids[0]) if ids else None
        if held is None:
            held = ctx.results.add("tool", _parsed(content), source=message.name, from_outside=OPEN in content)
            ids = [held.id]
        start = preview(held.value, list_rows=s.list_rows, text_chars=s.text_chars, depth=s.depth)
        view = {"set_aside": held.id, "size_tokens": size, "preview": "below, fenced" if held.outside else start,
                "note": f"Too large to show whole. read_back('{held.id}', part=..., rows='0:50', search=...) "
                        "returns more; cite figures by reference as usual."}
        artifact = {**(message.artifact if isinstance(message.artifact, dict) else {}), "result_ids": ids,
                    "set_aside": True}
        shown = json.dumps(view, ensure_ascii=False, default=str)
        if held.outside:
            shown += "\n" + fence_outside(json.dumps(start, ensure_ascii=False, default=str), held)
        return message.model_copy(update={"content": shown, "artifact": artifact})

    async def awrap_tool_call(self, request: ToolCallRequest,
                              handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]]
                              ) -> ToolMessage | Command[Any]:
        outcome = await handler(request)
        if not isinstance(outcome, ToolMessage):
            return outcome
        return self._set_aside(outcome, current(request.runtime))

    def wrap_tool_call(self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]]
                       ) -> ToolMessage | Command[Any]:
        outcome = handler(request)
        if not isinstance(outcome, ToolMessage):
            return outcome
        return self._set_aside(outcome, current(request.runtime))


def _find(rid: str, ctx: RunContext) -> Result | None:
    """A result by id as this agent cites it, or by its full id anywhere in the run."""
    return ctx.results.get(rid) or Results(ctx.store).get(rid)


def _rows(value: Any, rows: str) -> Any:
    start, _, end = rows.partition(":")
    lo, hi = int(start or 0), int(end) if end else None
    if isinstance(value, list):
        return value[lo:hi]
    if isinstance(value, dict):
        return {k: (v[lo:hi] if isinstance(v, list) else v) for k, v in value.items()}
    return value


def _search(value: Any, text: str) -> Any:
    needle = text.lower()
    if isinstance(value, list):
        return [v for v in value if needle in json.dumps(v, default=str).lower()]
    if isinstance(value, dict):
        return {k: _search(v, text) for k, v in value.items() if isinstance(v, list) or needle in str(v).lower()}
    if isinstance(value, str):
        return "\n".join(line for line in value.splitlines() if needle in line.lower())
    return value


def read_back_value(rid: str, ctx: RunContext, *, part: str | None = None, rows: str | None = None,
                    search: str | None = None) -> tuple[Any, str | None]:
    """What `read_back` returns, and why it can't when it can't."""
    rid = bare(rid)
    result = _find(rid, ctx)
    if result is None:
        return None, f"No result '{rid}' is held. Held: {', '.join(sorted(ctx.results.ids())[:40]) or 'none'}."
    value = result.value
    if part:
        found = resolve(f"{rid}.{part}", ctx.results if rid in ctx.results else Results(ctx.store))
        if found is None:
            return None, f"'{part}' names nothing in {rid}."
        value = found.value
    if search:
        value = _search(value, search)
    if rows:
        try:
            value = _rows(value, rows)
        except ValueError:
            return None, "rows is 'start:end', e.g. '0:50'."
    return value, None


def read_back_tool(max_tokens: int = OVER_TOKENS["worker"], chars_per_token: float = CHARS_PER_TOKEN) -> BaseTool:
    """The `read_back` tool, refusing returns over `max_tokens` with the narrower ways to ask."""

    async def read_back(id: str, runtime: Runtime, part: str | None = None, rows: str | None = None,
                        search: str | None = None) -> str:
        """Read a held result again: whole, one part (a field path such as `rows` or `totals.net`), a slice of
        rows ('0:50'), or only what matches `search`."""
        ctx = current(runtime)
        value, why_not = read_back_value(id, ctx, part=part, rows=rows, search=search)
        if why_not:
            return why_not
        text = json.dumps({"result": id, "part": part, "rows": rows, "search": search, "value": value},
                          ensure_ascii=False, default=str)
        if estimate(text, chars_per_token) > max_tokens:
            return (f"read_back_too_large: {id} is {estimate(text, chars_per_token)} tokens (limit {max_tokens}). "
                    "Ask for one part, fewer rows (rows='0:50'), or a search.")
        held = _find(bare(id), ctx)
        return fence_outside(text, held) if held is not None else text

    return StructuredTool.from_function(coroutine=read_back, name="read_back")
