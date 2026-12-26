"""Turning specs into LangGraph agents: each agent is `create_agent` with keystone's middleware in a fixed order,
its tools, and a system prompt assembled by code. Compiled graphs are cached by spec content, so an edited spec
compiles anew and an unchanged one is reused."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain_core.tools import BaseTool

from keystone.agents.grading import looked_for
from keystone.agents.graphs import compiled_graph
from keystone.agents.library import LibraryParts
from keystone.agents.machines import used_parts
from keystone.agents.middleware import middleware_of
from keystone.agents.phases import hands_in_fields
from keystone.agents.spending import Spending
from keystone.agents.toolroom import crowded
from keystone.agents.toolset import SWITCHED, named, tools_of
from keystone.artifacts import Artifacts
from keystone.computer import Computers
from keystone.computer.files import ComputerFiles
from keystone.context import (
    ContextConfig,
    PromptParts,
    assemble,
    read_prompt,
    term_index,
)
from keystone.context.after_question import Provider
from keystone.context.config import Kind
from keystone.core.check import team
from keystone.core.depth import BY_RESEARCH, RESEARCH, DepthSection
from keystone.core.errors import NotFoundError
from keystone.core.features import Features
from keystone.core.pack import Pack
from keystone.core.run import RunContext
from keystone.core.specdoc import spec_hash
from keystone.core.specs import AgentSpec, GraphSpec, OrchestratorSpec
from keystone.core.together import Together
from keystone.mcp.client import McpClient
from keystone.memory import Memory
from keystone.models import (
    ModelProvider,
    ModelQueue,
)
from keystone.rag import Knowledge

log = logging.getLogger("keystone.agents")
Extra = Callable[[AgentSpec, "Builder"], Sequence[Any]]
"""A hook that adds tools or middleware to every agent built (a plug-in's own)."""


@dataclass
class Builder:
    """Builds and caches agents for one project. It is the `Team` member calls use."""

    agents: dict[str, AgentSpec]
    models: ModelProvider
    pack: Pack | None = None
    context: ContextConfig = field(default_factory=ContextConfig)
    root: Path = field(default_factory=Path.cwd)
    defined_tools: dict[str, Any] = field(default_factory=dict)
    notes: list[Provider] = field(default_factory=list)
    """What stands after the question besides keystone's own notes, from what is built on top of agents."""
    notes_of_tools: dict[str, Provider] = field(default_factory=dict)
    """The same for the agents that have a tool, by its name."""
    checkpointer: Any = None
    store: Any = None
    """A LangGraph store, for what outlives a chat."""
    sandbox: Any = None
    """The chats' sandboxes (`keystone.sandbox.ChatSandbox`), for agents whose files are kept in one."""
    computers: Computers | None = None
    artifacts: Artifacts | None = None
    knowledge: Knowledge | None = None
    memory: Memory | None = None
    spending: Spending | None = None
    rules: bool = False
    """People have standing rules for actions (`keystone.agents.rules`)."""
    entry: Sequence[str] = ()
    """The agents people talk to; empty: those no other agent has as a member."""
    queue: ModelQueue | None = None
    middleware: list[Any] = field(default_factory=list)
    extra_tools: list[Extra] = field(default_factory=list)
    extra_middleware: list[Extra] = field(default_factory=list)
    mcp: McpClient | None = None
    features: Features = field(default_factory=Features)
    depths: DepthSection = field(default_factory=dict)
    fresh: Callable[[], RunContext] | None = None
    """Makes a context with what the project provides, for an agent that is used outside of a run."""
    _cache: dict[tuple[str, bool, str], Any] = field(default_factory=dict)
    _at: dict[str, Builder] = field(default_factory=dict)
    """This builder for each depth that was asked for."""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        if any(spec.research and self.features_for(spec).research for spec in self.agents.values()):
            self.depths = {**self.depths, RESEARCH: self.depths.get(RESEARCH, BY_RESEARCH)}

    def spec(self, name: str) -> AgentSpec:
        if name not in self.agents:
            raise NotFoundError(f"no agent named '{name}' (known: {', '.join(sorted(self.agents))})")
        return self.agents[name]

    def compiled(self, spec: AgentSpec, *, top: bool = False) -> Any:
        """The agent's graph. Members are built without a checkpointer (they run inside their caller's step)."""
        key = (spec_hash(spec), top, repr(self.works_beside(spec.name)))  # its teams give it tools and middleware
        with self._lock:
            if key not in self._cache:
                self._cache[key] = self.build(spec, top=top)
            return self._cache[key]

    def edition(self, agents: dict[str, AgentSpec]) -> Builder:
        """This builder for other versions of the agents, with graphs of its own: a run that began goes on with the
        builder it began with, and finds the team it knew there."""
        return replace(self, agents=agents, _cache={}, _at={}, _lock=threading.Lock())

    def at(self, depth: str | None) -> Builder:
        """This builder with the agents as they work at a step of `depth:`."""
        if depth is None:
            return self
        with self._lock:
            if depth not in self._at:
                self._at[depth] = self.edition({n: self.depths[depth].on(spec) for n, spec in self.agents.items()})
            return self._at[depth]

    def forget(self) -> None:
        """Drop cached graphs."""
        with self._lock:
            self._cache.clear()
            self._at.clear()

    def config_for(self, spec: AgentSpec) -> ContextConfig:
        kind: Kind = "orchestrator" if isinstance(spec, OrchestratorSpec) else "worker"
        return self.context.merged(spec.context).for_kind(kind)

    def features_for(self, spec: AgentSpec) -> Features:
        """The app's switches with the agent's own on top (an app-level off stays off)."""
        return self.features.merged(spec.features)

    def reads_files(self, name: str) -> bool:
        """Whether the agent, or someone in its team, can read files attached to the chat."""
        return self.team_has(name, "files")

    def makes_files(self, name: str) -> bool:
        """Whether the agent, or someone in its team, can make files."""
        return self.team_has(name, "artifacts")

    def drafts_requests(self, name: str) -> bool:
        """Whether the agent, or someone in its team, can draft requests."""
        return bool(self.pack and self.pack.requests.kinds) and self.team_has(name, "requests")

    def searches_documents(self, name: str) -> bool:
        """Whether the agent, or someone in its team, can search the project's collections."""
        return bool(self.knowledge) and self.team_has(name, "rag")

    def _anyone(self, name: str, has: Callable[[AgentSpec, Features], object]) -> bool:
        """Whether something holds of the agent or of someone in its team, by their settings and what is on for them."""
        return any(has(spec, self.features_for(spec)) for spec in team(name, self.agents))

    def is_advised(self, name: str) -> bool:
        """Whether the agent, or someone in its team, may ask an advisor."""
        return self._anyone(name, lambda spec, on: spec.advisor and on.advisor)

    def is_graded(self, name: str) -> bool:
        """Whether what the agent, or someone in its team, hands in is graded before it goes out."""
        return self._anyone(name, lambda spec, on: spec.ending and spec.ending.rubric and on.rubric)

    def compares_sources(self, name: str) -> bool:
        """Whether what the agent, or someone in its team, cites from outside is compared with its source."""
        return self._anyone(name, lambda spec, on: spec.ending and spec.ending.sources and on.sources)

    def researches(self, name: str) -> bool:
        """Whether the agent, or someone in its team, looks into a question over several rounds."""
        return self._anyone(name, lambda spec, on: spec.research and on.research)

    def computer_parts(self, name: str) -> set[str]:
        """The parts of a computer that the agent, or someone in its team, uses."""
        members = team(name, self.agents) if name in self.agents else []
        return {part for spec in members for part in used_parts(spec, self.features_for(spec))}

    def remembers(self, name: str) -> list[str]:
        """The kinds of memory the agent uses."""
        spec = self.agents.get(name)
        if not self.memory or spec is None or not self.features_for(spec).memory:
            return []
        if spec.memory is not None:
            return [k for k in spec.memory if k in self.memory.kinds]
        members = {m.name for s in self.agents.values() if isinstance(s, OrchestratorSpec) for m in s.member_refs()}
        return list(self.memory.kinds) if name in self.entry or (not self.entry and name not in members) else []

    def team_has(self, name: str, feature: str) -> bool:
        """Whether the agent, or someone in its team, has one of the feature's tools, and the feature is on."""
        members = team(name, self.agents) if name in self.agents else []
        return any(SWITCHED[feature] & named(s) and getattr(self.features_for(s), feature) for s in members)

    def tools_for(self, spec: AgentSpec) -> list[BaseTool]:
        return tools_of(self, spec)

    def owners(self, entry: str) -> dict[str, list[str]]:
        """Each tool of `entry`'s team and the agents that have it."""
        out: dict[str, list[str]] = {}
        for spec in team(entry, self.agents):
            for name in {t.name for t in self.tools_for(spec)}:
                out.setdefault(name, []).append(spec.name)
        return out

    def middleware_for(self, spec: AgentSpec, tools: list[BaseTool]) -> list[Any]:
        return middleware_of(self, spec, tools)

    def prompt_for(self, spec: AgentSpec) -> str:
        return assemble(self._prompt_parts(spec))

    def authored(self, spec: AgentSpec) -> list[str]:
        """What the project itself wrote of the agent's prompt."""
        return self._prompt_parts(spec).authored()

    def _prompt_parts(self, spec: AgentSpec) -> PromptParts:
        pack = self.pack
        return PromptParts(
            kind=spec.kind, label=spec.label, description=spec.description, plain=spec.ends_in_text,
            parts=getattr(spec.ending, "parts", None),
            fields=hands_in_fields(spec),
            base=read_prompt(spec.base_prompt, self.root),
            pack_prompt=pack.prompts.get("system") if pack else None,
            agent_prompt=read_prompt(spec.prompt, self.root) or (pack.prompts.get(spec.name) if pack else None),
            lessons=spec.lessons,
            definitions={h: pack.definitions[h] for h in (spec.definitions or []) if h in pack.definitions}
            if pack else {},
            term_index=term_index(list(pack.glossary.terms)) if pack and pack.glossary.terms
            and self.config_for(spec).glossary.define_tool else None,
            advised=spec.advisor is not None and self.features_for(spec).advisor,
            assists=spec.tool_names() if spec.role == "assistant" else None,
            away=spec.mcp.server if spec.mcp and self.mcp and self.mcp.lacks(spec.mcp) else None,
            criteria=looked_for(spec, self.features_for(spec), self.root),
        )

    def library(self, spec: AgentSpec) -> LibraryParts:
        """What the agent takes from LangChain and Deep Agents as they are."""
        on = self.features_for(spec)
        computer = ComputerFiles(self.computers) if self.computers is not None and on.terminal else None
        return LibraryParts(spec, self.models.get, self.root, self.pack, self.sandbox, computer,
                            self.config_for(spec).summary, approvals=on.approvals)

    def works_together(self, name: str) -> list[Together]:
        """What `together:` says of each team in the agent's own, its members' teams included."""
        found = team(name, self.agents) if name in self.agents else []
        return [together for s in found if (together := self.together(s)) is not None]

    def together(self, spec: AgentSpec) -> Together | None:
        """How the agent's own team works together, unless that is switched off."""
        rules = spec.together if isinstance(spec, OrchestratorSpec) and self.features_for(spec).together else None
        return rules if rules is not None and rules.on else None

    def works_beside(self, name: str) -> list[Together]:
        """What `together:` says of each team that the agent is a member of."""
        return [together for s in self.agents.values() if isinstance(s, OrchestratorSpec)
                and name in {m.name for m in s.member_refs()} and (together := self.together(s)) is not None]

    def build(self, spec: AgentSpec, *, top: bool = False) -> Any:
        if isinstance(spec, GraphSpec):
            return compiled_graph(spec, checkpointer=self.checkpointer if top else None, store=self.store)
        tools = self.tools_for(spec)
        middleware = self.middleware_for(spec, tools)
        if problem := crowded(spec.name, tools, middleware):
            log.warning("%s", problem)
        return create_agent(
            self.models.get(spec.model, spec.effort), tools=tools, system_prompt=self.prompt_for(spec),
            middleware=middleware, context_schema=RunContext,
            checkpointer=self.checkpointer if top else None, store=self.store, name=spec.name,
        )
