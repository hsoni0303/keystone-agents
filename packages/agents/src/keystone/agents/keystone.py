"""`Keystone`: a project's agents, ready to ask. Build it from Python objects or from `keystone.yaml`; ask a question
and get the checked answer; stream the run's events; steer a running question; resume one waiting on the person;
swap an agent's spec while the process runs."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from keystone.agents.asking import Asking
from keystone.agents.build import Builder
from keystone.agents.editing import Editing, with_prompts
from keystone.agents.editions import Editions
from keystone.agents.elsewhere import a2a_config, meet
from keystone.agents.hearing import HearsRules
from keystone.agents.keeping import KeptRuns, LastingRuns, Runs
from keystone.agents.making import equip
from keystone.agents.problems import agent_problems
from keystone.agents.requests import Requests, RequestsConfig
from keystone.agents.rules import ApprovalRules, ApprovalsConfig
from keystone.agents.spending import Spending, SpendingConfig
from keystone.agents.watched import Watched
from keystone.artifacts import Artifacts, ArtifactsConfig
from keystone.computer import ComputerConfig, Computers
from keystone.context import ContextConfig
from keystone.core.check import flatten, not_installed, team
from keystone.core.daynames import unnamed_days
from keystone.core.depth import DepthStep
from keystone.core.display import Display
from keystone.core.errors import ConfigError, Problem
from keystone.core.features import Features
from keystone.core.langsmith import without_detours
from keystone.core.pack import Pack, cross_check, load_pack
from keystone.core.principal import ANONYMOUS, Principal
from keystone.core.project import Project, load_project
from keystone.core.run import RunContext
from keystone.core.settings import as_settings, given
from keystone.core.specs import AgentSpec
from keystone.core.specstore import InMemorySpecStore, SpecRegistry
from keystone.core.state import TURNS
from keystone.documents import Attachments, FilesConfig
from keystone.mcp.client import McpClient
from keystone.mcp.config import McpServerConfig
from keystone.memory import Memory, MemoryConfig
from keystone.models import ConfiguredModels, ModelProvider, ModelQueue
from keystone.rag import CollectionConfig, Knowledge
from keystone.sandbox import DataTasks, SandboxConfig
from keystone.storage import (
    HeldRuns,
    LastingRequests,
    LastingRules,
    LastingSpecs,
    LastingSpending,
    RequestsHere,
    RulesHere,
    SpendingHere,
    Storage,
    StorageConfig,
)
from keystone.tools import (
    PageReader,
    WebConfig,
    WebSearch,
    is_measure,
)
from keystone.tools.sight import page_reader

SECTIONS_USED = ("models", "depth", "context", "mcp", "web", "files", "sandbox", "computer", "artifacts", "knowledge",
                 "storage", "requests")
SWITCHED_ON = ("approvals", "memory", "spending", "a2a")
"""What a project has only once `keystone.yaml` says something about it."""


def _models(models: Any, default: str | None) -> ModelProvider:
    if models is None:
        return ConfiguredModels({}, default)
    if isinstance(models, BaseChatModel):
        return ConfiguredModels({"default": models}, "default")
    if isinstance(models, Mapping):
        return ConfiguredModels(dict(models), default)
    provider: ModelProvider = models
    return provider


def _specs(agents: Sequence[AgentSpec] | Mapping[str, AgentSpec]) -> dict[str, AgentSpec]:
    listed = list(agents.values()) if isinstance(agents, Mapping) else list(agents)
    return flatten(listed)


class Keystone(Asking, Editing):
    def __init__(self, agents: Sequence[AgentSpec] | Mapping[str, AgentSpec] = (), *, models: Any = None,
                 default_model: str | None = None, entry: str | Sequence[str] | None = None,
                 pack: Pack | str | Path | None = None, context: ContextConfig | Mapping[str, Any] | None = None,
                 tools: Mapping[str, Any] | None = None, middleware: Sequence[Any] = (), checkpointer: Any = None,
                 store: Any = None, queue: ModelQueue | None = None, root: str | Path | None = None,
                 features: Features | Mapping[str, Any] | None = None, display: Display | None = None,
                 project: Project | None = None, check: bool = True,
                 mcp: McpClient | Mapping[str, Any] | None = None,
                 web: WebSearch | WebConfig | Mapping[str, Any] | None = None,
                 files: FilesConfig | Mapping[str, Any] | None = None,
                 sandbox: SandboxConfig | Mapping[str, Any] | None = None,
                 artifacts: Artifacts | ArtifactsConfig | Mapping[str, Any] | None = None,
                 knowledge: Knowledge | Mapping[str, Any] | None = None,
                 storage: Storage | StorageConfig | Mapping[str, Any] | None = None,
                 requests: RequestsConfig | Mapping[str, Any] | None = None,
                 approvals: ApprovalsConfig | Mapping[str, Any] | None = None,
                 memory: MemoryConfig | Mapping[str, Any] | None = None,
                 spending: SpendingConfig | Mapping[str, Any] | None = None,
                 computer: ComputerConfig | Mapping[str, Any] | None = None, a2a: Any = None,
                 depth: Mapping[str, DepthStep | Mapping[str, Any]] | None = None) -> None:
        folder = Path(root).resolve() if root else Path.cwd()
        self.registry = SpecRegistry({name: with_prompts(spec, folder) for name, spec in _specs(agents).items()},
                                     check=partial(agent_problems, self), trial=self._unbuildable)
        self.agents = self.registry.agents
        self.entry = [entry] if isinstance(entry, str) else list(entry or [])
        self.pack = load_pack(pack) if isinstance(pack, str | Path) else pack
        self.features = as_settings(Features, features)
        self._reads(web, as_settings(FilesConfig, files), Path(root) if root else None)
        self.display = display or (self.pack.display if self.pack else Display())
        self.project = project
        self.models = _models(models, default_model)
        if self.models.names():
            self.attachments.see = page_reader(self.models, self.attachments.config.pictures.model)
        self.artifacts = artifacts if isinstance(artifacts, Artifacts) else Artifacts(
            as_settings(ArtifactsConfig, artifacts), folder if root else None)
        self.knowledge = knowledge if isinstance(knowledge, Knowledge) else Knowledge(
            {k: as_settings(CollectionConfig, v) for k, v in (knowledge or {}).items()}, self.models, folder,
            limits=self.attachments.config.read, see=self.attachments.see, pictures=self.attachments.config.pictures)
        self.data_tasks = DataTasks(as_settings(SandboxConfig, sandbox), self.models, queue, folder)
        self.computers = Computers(as_settings(ComputerConfig, computer), folder, self.page_reader.config.blocked_sites)
        without_detours()
        self.mcp = mcp if isinstance(mcp, McpClient) else McpClient(
            {k: as_settings(McpServerConfig, v) for k, v in (mcp or {}).items()},
            Path(root) if root else None)
        self.builder = Builder(
            agents=self.agents, models=self.models, pack=self.pack,
            context=as_settings(ContextConfig, context), root=folder, defined_tools=dict(tools or {}),
            checkpointer=checkpointer if checkpointer is not None else InMemorySaver(),
            store=store if store is not None else InMemoryStore(), sandbox=self.data_tasks.chats, queue=queue,
            computers=self.computers, artifacts=self.artifacts, knowledge=self.knowledge, entry=self.entry,
            middleware=list(middleware), mcp=self.mcp, features=self.features,
            depths={name: as_settings(DepthStep, step) for name, step in (depth or {}).items()},
            fresh=self.context)
        equip(self.artifacts, lambda: self.builder, self.computers.config.docker)
        self.editions = Editions(lambda: self.builder, self.registry.errors)
        self._live: dict[str, RunContext] = {}
        if isinstance(storage, Mapping):
            storage = StorageConfig.model_validate(storage)
        if isinstance(storage, StorageConfig):
            storage = Storage(storage) if storage.url else None
        self.storage = storage
        self._given = (checkpointer, store)
        self.runs: Runs = KeptRuns()
        self.services: dict[str, Any] = {}
        """What other areas give every run (`ctx.service(name)`)."""
        self.own_features: dict[str, Callable[[Principal], str | None]] = {}
        """Features of the project itself, which stand in `GET /capabilities` beside ours: why each is off for a person,
        or None when it is on."""
        self.rules = ApprovalRules(approvals, self.open)
        self.builder.rules = bool(self.rules)
        self.builder.extra_middleware += [self._hears_rules] if self.rules.config.from_chat else []
        self.spending = self.builder.spending = Spending(spending, self.models, self.display, self.open,
                                                         on=self.features.spending)
        self.on_forget: list[Callable[[str], Awaitable[None]]] = [self.spending.forget_chat, self.rules.forget_chat]
        """Called with a stored chat that is deleted."""
        self.on_run = [self.rules.note, self.spending.note]
        self.on_end = [self.spending.ended]
        self.on_close: list[Callable[[], Awaitable[None]]] = []
        """Called as this Keystone closes, before it lets go of the database."""
        self.requests = Requests(self.pack, self.display, as_settings(RequestsConfig, requests), self.open)
        self.memory = self.builder.memory = Memory(
            None if memory is None else as_settings(MemoryConfig, memory),
            self.models, store=lambda: self.builder.store, turns=self.turns, is_measure=is_measure(self.pack))
        self.a2a = a2a_config(a2a)
        if check:
            errors = [p for p in self.problems() if p.severity == "error"]
            if errors:
                raise ConfigError(f"the agents have {len(errors)} problem(s)", problems=errors)

    def _reads(self, web: WebSearch | WebConfig | Mapping[str, Any] | None, files: FilesConfig,
               root: Path | None) -> None:
        """What brings pages and files in."""
        pages = None if web is None or isinstance(web, WebSearch) else as_settings(WebConfig, web)
        self.web_search = web if isinstance(web, WebSearch) else WebSearch(
            pages.search, blocked=pages.fetch.blocked_sites) if pages and pages.search else None
        self.attachments = Attachments(files, root)
        self.page_reader = PageReader(pages.fetch if pages else None, limits=files.read)

    def service[T](self, name: str, make: Callable[[Keystone], T]) -> T:
        """The part under this name that was made for it before, or a new one. Never `get(name) or make()`: a part that
        is switched off counts as false, and would be made a second time without its settings."""
        made: T = self.services[name] if name in self.services else make(self)
        return made

    @classmethod
    def from_yaml(cls, path: str | Path | None = None, **options: Any) -> Keystone:
        """A Keystone for `keystone.yaml` (or the file `KEYSTONE_PROJECT` names)."""
        return cls.from_project(load_project(path), **options)

    @classmethod
    def from_project(cls, project: Project, **options: Any) -> Keystone:
        cfg = project.config
        options.setdefault("tools", cfg.tools)
        options.setdefault("default_model", cfg.default_model)
        for name in SECTIONS_USED:
            options.setdefault(name, project.section(name))
        for name in SWITCHED_ON:
            options.setdefault(name, project.sections.get(name))
        return cls(project.agents, entry=cfg.entry, pack=project.pack, root=project.root, features=cfg.features,
                   project=project, **options)

    def problems(self) -> list[Problem]:
        """Every problem with the agents (and the project they came from), at once."""
        project = self.project
        found = list(project.problems) if project is not None else []
        found += agent_problems(self, self.agents, project.lines.locate if project is not None else None)
        if unnamed_days(self.display):
            found += not_installed(f"the names of days and months in `display.locale: {self.display.locale}` need",
                                   "languages", "babel", severity="warning")
        return found + (cross_check(self.pack) if self.pack is not None else []) + self.set_aside()

    def _hears_rules(self, spec: AgentSpec, builder: Builder) -> list[Any]:
        return [HearsRules(self.rules, lambda: [
            tool for one in team(spec.name, builder.agents) for tool in builder.tools_for(one)])]

    async def turns(self, thread_id: str) -> list[dict[str, Any]]:
        """A chat's answered questions, as its state keeps them."""
        found = await self.builder.checkpointer.aget_tuple({"configurable": {"thread_id": thread_id,
                                                                             "checkpoint_ns": ""}})
        return list(found.checkpoint["channel_values"].get(TURNS) or []) if found is not None else []

    def agent(self, name: str | None = None) -> AgentSpec:
        return self.builder.spec(name or self._default_agent())

    def reads_files(self, name: str | None = None) -> bool:
        """Whether the agent, or someone in its team, can read files attached to the chat."""
        return self.builder.reads_files(name or self._default_agent())

    def makes_files(self, name: str | None = None) -> bool:
        """Whether the agent, or someone in its team, can make files."""
        return self.builder.makes_files(name or self._default_agent())

    def drafts_requests(self, name: str | None = None) -> bool:
        """Whether the agent, or someone in its team, can draft requests."""
        return self.builder.drafts_requests(name or self._default_agent())

    def remembers(self, name: str | None = None) -> list[str]:
        """The kinds of memory the agent uses."""
        return self.builder.remembers(name or self._default_agent())

    async def model_down(self, name: str | None = None) -> bool:
        """Whether the agent's own model server has answered nothing for a while: a question would only wait for it."""
        health = self.models.health(self.agent(name).model) if isinstance(self.models, ConfiguredModels) else None
        return health is not None and await health.is_down()

    def searches_documents(self, name: str | None = None) -> bool:
        """Whether an agent, or someone in its team, can search the project's collections of documents."""
        return self.builder.searches_documents(name or self._default_agent())

    def label(self, name: str) -> str:
        """The agent's display name: the pack's `labels.yaml`, else the spec's label."""
        from_pack = self.pack.labels.agents.get(name) if self.pack is not None else None
        return from_pack or self.agent(name).label or name

    def _default_agent(self) -> str:
        if self.entry:
            return self.entry[0]
        if len(self.agents) == 1:
            return next(iter(self.agents))
        callers = {m.name for s in self.agents.values() for m in getattr(s, "member_refs", list)()}
        tops = [n for n in self.agents if n not in callers]
        if len(tops) == 1:
            return tops[0]
        raise ConfigError("say which agent to use: there is no single entry agent", fix="set `entry:` or agent=")

    async def prepare(self, *, refresh: bool = False) -> None:
        """Open the storage, take over what was edited on another server, list the MCP tools every agent's `mcp:`
        binding names (once; `refresh` lists again), and read the cards of agents elsewhere. `ask`, `resume` and
        `stream` call it; call it yourself before `compile`."""
        await self.refresh()
        ready = None
        while ready is not self.builder:  # an edit taken over meanwhile may bring tools of its own
            ready = self.builder
            await self.list_tools(ready, refresh=refresh)

    async def list_tools(self, team: Builder, *, refresh: bool = False) -> None:
        """List the MCP tools these versions of the agents name, and meet those of them that are elsewhere. One that
        doesn't answer keeps nobody from working."""
        changed = await self.mcp.prepare([s.mcp for s in team.agents.values() if s.mcp], refresh=refresh)
        if (self.features.a2a and await meet(team.agents)) or changed:
            team.forget()

    async def open(self) -> None:
        """Connect to the database, if the project has one, and keep runs there. A checkpointer or a store of your own
        stays yours, and so do `requests.store` and `registry.store`."""
        if self.features.sandbox:
            self.data_tasks.open()
        if self.storage is None or not await self.storage.open():
            return
        checkpointer, store = self._given
        self.builder.checkpointer = checkpointer if checkpointer is not None else self.storage.checkpointer
        self.builder.store = store if store is not None else self.storage.store
        self.builder.forget()
        self.editions.forget()
        self.runs = LastingRuns(HeldRuns(self.storage), self.editions)
        if type(self.registry.store) is InMemorySpecStore:
            self.registry.store = LastingSpecs(self.storage, partial(given, root=self.builder.root))
        if type(self.requests.store) is RequestsHere:
            self.requests.store = LastingRequests(self.storage)
        if type(self.rules.store) is RulesHere:
            self.rules.store = LastingRules(self.storage)
        if type(self.spending.store) is SpendingHere:
            self.spending.store = LastingSpending(self.storage)

    async def close(self) -> None:
        """Finish what is still being remembered, and let go of the database, if there is one. The next question opens
        it again."""
        await self.memory.close()
        for finish in self.on_close:
            await finish()
        await self.requests.close()
        await self.computers.close()
        await self.data_tasks.close()
        if self.storage is not None:
            await self.storage.close()

    async def forget(self, thread_id: str) -> None:
        """Delete a chat: its messages, results, files, drafts and what was remembered of it. End its run first. A
        request that was sent to somebody stays."""
        await self.open()
        await self.runs.forget(thread_id)
        await self.requests.store.leave_chat(thread_id)
        for left in self.on_forget:
            await left(thread_id)
        await self.builder.checkpointer.adelete_thread(thread_id)
        await self.memory.forget_chat(thread_id)
        await self.computers.forget(thread_id)
        for gone in (self.attachments.folders.drop, self.artifacts.store.folders.drop, self.data_tasks.chats.forget):
            await asyncio.to_thread(gone, thread_id)

    def compile(self, name: str | None = None, *, team: Builder | None = None) -> Any:
        """The agent's LangGraph graph, with this Keystone's checkpointer; invoke it with `context=ks.context()`.
        `team`: the agents in other versions than those of now."""
        if self.storage is not None and self.storage.checkpointer is None:
            raise ConfigError("the storage is not open yet", fix="await keystone.open() before compile")
        builder = team or self.builder
        return builder.compiled(builder.spec(name or self._default_agent()), top=True)

    def context(self, user: str | Principal | None = None, *, thread_id: str | None = None, channel: str = "chat",
                roles: Sequence[str] = (), scopes: Sequence[str] = (), incognito: bool = False) -> RunContext:
        """A run context for one question. The principal comes from your auth, never from a model. `incognito`: from
        this question on the chat reads nothing that is remembered of the person, and nothing of it is remembered."""
        if isinstance(user, Principal):
            principal = user
        elif user is None:
            principal = ANONYMOUS
        else:
            principal = Principal(user_id=user, channel=channel, roles=frozenset(roles), scopes=frozenset(scopes))
        services: dict[str, Any] = {"pack": self.pack, "keystone": self, "web_search": self.web_search,
                                    "page_reader": self.page_reader, "attachments": self.attachments,
                                    "data_tasks": self.data_tasks,
                                    "computers": self.computers, "artifacts": self.artifacts,
                                    "requests": self.requests, "tool_owners": self.builder.owners,
                                    "trusted_sites": self.page_reader.config.sites, **self.services}
        ctx = RunContext(principal=principal, thread_id=thread_id, display=self.display, features=self.features,
                         services=services, incognito=incognito)
        if self.page_reader.config.in_browser and any(
                "browser" in self.builder.computer_parts(name) for name in self.agents):
            ctx.services["page_reader"] = Watched(ctx, self.page_reader, needed=True)
        return ctx

    def file(self, thread_id: str, artifact: str, name: str) -> Path:
        """Where a file an agent made is kept."""
        return self.artifacts.store.file(thread_id, artifact, name)
