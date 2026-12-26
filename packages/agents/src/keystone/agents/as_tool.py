"""Any keystone agent as a plain LangChain tool, for use in another agent or framework. Inside a keystone run it runs
as a member call (its own frame, the run's store); elsewhere it gets a fresh run context.

When the agent read outside content, its whole answer comes back fenced (G13). Another framework's model has never
heard of keystone's fences, so there the rule comes with it."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from keystone.agents.frame import call_id_for
from keystone.agents.members import MEMBER_KINDS, Team
from keystone.core.fencing import FENCE_RULE, fence
from keystone.core.run import RunContext
from keystone.core.sources import outside_sources
from keystone.core.specs import AgentSpec
from keystone.core.tooling import Runtime


def agent_as_tool(spec: AgentSpec, team: Team, *, name: str | None = None, description: str | None = None,
                  returns: str | None = None) -> BaseTool:
    """`spec` as a tool taking `question`. `returns="text"` gives the rendered answer; `"report"` its JSON."""
    settings = spec.as_tool
    tool_name = name or (settings.name if settings else spec.name)
    what = returns or (settings.returns if settings else "text")
    about = description or (settings.description if settings and settings.description else spec.description)

    async def ask(question: str, runtime: Runtime = None) -> str:  # type: ignore[assignment]
        outer = getattr(runtime, "context", None)
        if isinstance(outer, RunContext):
            ctx = outer.child(spec.name, call_id_for(outer, tool_name, runtime.tool_call_id if runtime else None),
                              spec.kind)
        else:
            ctx = fresh() if (fresh := getattr(team, "fresh", None)) else RunContext()
        final = await MEMBER_KINDS.get(spec.kind)(spec, ctx, question, team)
        if what == "report":
            text = json.dumps({k: final.get(k) for k in ("object", "figures", "flags")}, ensure_ascii=False,
                              default=str)
        else:
            flags: list[Any] = final.get("flags") or []
            text = (final.get("text") or "") + ("\n\nNotes: " + "; ".join(map(str, flags)) if flags else "")
        if not outside_sources(ctx, under=ctx.frame.call_id):
            return text
        fenced = fence(text, spec.name, "answer")
        return fenced if isinstance(outer, RunContext) else f"{FENCE_RULE}\n\n{fenced}"

    return StructuredTool.from_function(coroutine=ask, name=tool_name, description=about or f"Ask {spec.label}.")
