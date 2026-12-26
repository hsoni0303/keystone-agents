"""The tools an agent has: what its spec names, what it has without naming it, its team and memory, and its computer,
less what the feature switches take away."""

from __future__ import annotations

from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool

from keystone.agents.advisor import advisor_of
from keystone.agents.again import ask_again_tool
from keystone.agents.board import board_tools
from keystone.agents.code import CODE_TOOLS
from keystone.agents.machines import tools_on
from keystone.agents.members import delegate_tool
from keystone.agents.notes import note_tools
from keystone.agents.plans import plan_tools
from keystone.agents.research import research_tool
from keystone.agents.slow import slow_among, wait_tool
from keystone.agents.workflow import phases_tool
from keystone.artifacts import ARTIFACT_TOOLS, make_artifact_tool
from keystone.artifacts.tool import NAME as MAKE_ARTIFACT
from keystone.context import recall_tool
from keystone.core.specs import AgentSpec, OrchestratorSpec
from keystone.rag import KNOWLEDGE_TOOLS, read_document_tool, readable, search_docs_tool
from keystone.rag.reading import NAME as READ_DOCUMENT
from keystone.rag.tool import NAME as SEARCH_DOCS
from keystone.tools import (
    BRIEF_TOOLS,
    CALENDAR_TOOLS,
    CHANNEL_TOOLS,
    FILE_TOOLS,
    FOLDER_TOOLS,
    MAIL_TOOLS,
    NOTE_TOOLS,
    OWN_AGENT_TOOLS,
    REQUEST_TOOLS,
    SKILL_TOOLS,
    STANDING_TOOLS,
    TODO_TOOLS,
    TOOLS,
    WATCH_MAIL,
    WEB_TOOLS,
    build_tools,
    draft_request_tool,
    meta_of,
    with_meta,
)
from keystone.tools.requests import NAME as DRAFT_REQUEST

if TYPE_CHECKING:
    from keystone.agents.build import Builder

SWITCHED: dict[str, frozenset[str]] = {
    "web": WEB_TOOLS, "files": FILE_TOOLS, "sandbox": CODE_TOOLS, "artifacts": ARTIFACT_TOOLS, "rag": KNOWLEDGE_TOOLS,
    "requests": REQUEST_TOOLS, "standing": STANDING_TOOLS | {WATCH_MAIL}, "channels": CHANNEL_TOOLS,
    "todos": TODO_TOOLS, "folder": FOLDER_TOOLS, "notes": NOTE_TOOLS, "brief": BRIEF_TOOLS,
    "own_agents": OWN_AGENT_TOOLS,
    "skills": SKILL_TOOLS, "mail": MAIL_TOOLS, "calendar": CALENDAR_TOOLS,
    "calculate": frozenset({"calculate"})}
"""Each feature's tools, which its switch takes away. An agent may name every one of them; those of a feature the
project has not set up are left out."""
FEATURE_TOOLS = frozenset[str]().union(*SWITCHED.values())


def named(spec: AgentSpec) -> set[str]:
    """The tools an agent has by name; `knowledge:` alone is enough to search it and to read on."""
    return {*spec.tool_names(), *(KNOWLEDGE_TOOLS if spec.knowledge else [])}


def tools_of(team: Builder, spec: AgentSpec) -> list[BaseTool]:
    on = team.features_for(spec)
    off = {name for feature, names in SWITCHED.items() if not getattr(on, feature) for name in names}
    served = team.mcp.tools(spec.mcp) if spec.mcp and team.mcp else []
    made = _made(team, spec, named(spec) - off - set(team.defined_tools))
    defined = {**made, **team.defined_tools}
    elsewhere = {t.name for t in served} | (FEATURE_TOOLS - {*TOOLS.names(), *defined})
    tools = served + build_tools([r for r in spec.tools if not (isinstance(r, str) and r in elsewhere)], defined)
    names = {t.name for t in tools}
    tools += build_tools([n for n in _given(team, spec, made) if n not in names], defined)
    if isinstance(spec, OrchestratorSpec) and spec.member_refs():
        planning = spec.planning if on.planning else "off"
        work: list[BaseTool] = [] if planning == "always" else [delegate_tool(spec, team)]
        if planning != "off":
            work += plan_tools(spec, team)
        if (together := team.together(spec)) and together.ask_again:
            work.append(ask_again_tool(spec, team))
        tools += [with_meta(t, kind="keystone") for t in work]
        if on.workflow and spec.workflow is not None:
            tools.append(phases_tool(spec, team, spec.workflow))
    if on.research and spec.research is not None:
        tools.append(research_tool(spec, team, team.models, team.knowledge if on.rag else None, on.web))
    beside = team.works_beside(spec.name)
    if any(together.notes for together in beside):
        tools += note_tools()
    if any(together.board for together in beside):
        tools += board_tools()
    if team.memory and (kinds := team.remembers(spec.name)):
        tools += team.memory.tools(kinds, can_ask=on.ask_user and spec.ask_user is not False)
    tools += tools_on(team.computers, spec, on)
    for extra in team.extra_tools:
        tools += list(extra(spec, team))
    tools = [t for t in tools if t.name not in off and (
        on.approvals or (t.name not in spec.approval and meta_of(t).approval != "required"))]
    if on.slow_tools and (slow := slow_among(spec, tools)):
        tools.append(wait_tool(slow))
    return [*tools, advisor.tool()] if (advisor := advisor_of(team, spec, tools)) is not None else tools


def _made(team: Builder, spec: AgentSpec, wanted: set[str]) -> dict[str, BaseTool]:
    """The tools made for this agent from what the project has set up."""
    made: dict[str, BaseTool] = {}
    if team.artifacts is not None and MAKE_ARTIFACT in wanted:
        made[MAKE_ARTIFACT] = make_artifact_tool(team.artifacts)
    if team.pack is not None and team.pack.requests.kinds and DRAFT_REQUEST in wanted:
        made[DRAFT_REQUEST] = draft_request_tool(team.pack.requests.kinds)
    if team.knowledge:
        opened = readable(team.knowledge, spec.knowledge) if READ_DOCUMENT in wanted else ()
        if SEARCH_DOCS in wanted:
            made[SEARCH_DOCS] = search_docs_tool(team.knowledge, spec.knowledge, opened)
        if opened:
            made[READ_DOCUMENT] = read_document_tool(team.knowledge, opened)
    if (recall := team.config_for(spec).recall).enabled:
        made["recall"] = with_meta(recall_tool(recall), kind="keystone")
    return made


def _given(team: Builder, spec: AgentSpec, made: dict[str, BaseTool]) -> list[str]:
    """The tools an agent has without naming them."""
    asks = isinstance(spec, OrchestratorSpec) if spec.ask_user is None else spec.ask_user
    given = {**{name: name in made for name in (SEARCH_DOCS, READ_DOCUMENT, "recall")}, "read_back": True,
             "define": bool(team.pack and team.pack.glossary.terms and team.config_for(spec).glossary.define_tool),
             "ask_user": team.features_for(spec).ask_user and asks,
             "calculate": spec.checks_figures}
    return [name for name, has in given.items() if has]


def lent(tools: list[BaseTool]) -> dict[str, BaseTool]:
    """The tools a sub-agent may have: the agent's own, without those that answer, ask or delegate for it."""
    return {t.name: t for t in tools if meta_of(t).kind != "keystone" or t.name == "read_back"}
