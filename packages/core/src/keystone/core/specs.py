"""Agent specs: validated descriptions of agents, written in YAML or Python. YAML and Python build the same objects.

Every agent is a `worker` (does the work with its tools, returns a report) or an `orchestrator` (delegates to
members, writes the answer). A member may also be a `remote` agent (A2A) or a `graph` (any LangGraph graph).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from keystone.core.features import Features
from keystone.core.principal import Effort
from keystone.core.research import ResearchSettings
from keystone.core.specparts import (
    PLAIN,
    A2ABinding,
    AdvisorSettings,
    AnswerSettings,
    AsTool,
    Filesystem,
    Guarantees,
    Limits,
    McpBinding,
    Planning,
    PlanSettings,
    ReportSettings,
    RouterSettings,
    SlowSettings,
    SpecPart,
    SubAgentSettings,
    ToolRef,
    switched,
)
from keystone.core.together import Together
from keystone.core.workflow import WorkflowSettings


class AgentSpec(SpecPart):
    """Fields every kind shares."""

    name: str = Field(default="", description="taken from its key")
    kind: str = Field(description="`worker`, `orchestrator`, `graph` or `remote`")
    description: str = Field(default="", description="what it is for, as others that may call it read it")
    model: Any = Field(default=None, description="a named model (default: `default_model`)")
    effort: Effort | None = Field(default=None, description="how hard the model thinks")
    prompt: str | None = Field(default=None, description="its own instructions, added to keystone's: text or a file")
    for_person: str | None = Field(default=None, description=(
        "added to that when a person asks it and reads the answer: how it talks to them"))
    for_lead: str | None = Field(default=None, description=(
        "added to that when another agent asks it: how it reports"))
    base_prompt: str | None = Field(default=None, description=(
        "in place of keystone's own instructions for the kind: text or a file, with {label} and {description}"))
    skills: list[str] = Field(default_factory=list, description="folders of SKILL.md files it opens when it needs one")
    filesystem: Filesystem | None = Field(default=None, description="Deep Agents' file tools")
    subagents: list[SubAgentSettings] = Field(default_factory=list, description="Deep Agents' own sub-agents")
    tools: list[ToolRef] = Field(default_factory=list, description=(
        "tool names, each optionally with settings: `{name: {...}}`"))
    computer: list[Literal["browser", "terminal", "screen"]] = Field(default_factory=list, description=(
        "the parts of a computer it may use, one or several (default: none)"))
    slow: SlowSettings | None = Field(default=None, description=(
        "slow tools it does not wait for, as a list or with settings: it goes on, and reads what they bring later"))
    mcp: McpBinding | None = Field(default=None, description="the MCP server whose tools it has")
    advisor: AdvisorSettings | None = Field(default=None, description=(
        "a stronger model it may ask in the middle of its work"))
    knowledge: list[str] = Field(default_factory=list, description="collections it may search")
    research: ResearchSettings | None = Field(default=None, description=(
        "the tool `research`: code searches and reads for many questions at once, over several rounds, and brings "
        "back statements with the passages they stand in; `true` or with settings (default: none)"))
    memory: list[str] | None = Field(default=None, description=(
        "kinds of memory it uses (default: every kind there is, for an agent people talk to)"))
    guarantees: Guarantees = Field(default_factory=Guarantees, description="what its model sees of the data")
    limits: Limits = Field(default_factory=Limits, description="what one run may use")
    role: Literal["assistant"] | None = Field(default=None, description=(
        "`assistant`: the one agent that each person has for everything. It has one lasting chat with each "
        "(`GET /assistant`), and hands longer work on where `channels.long_work` says so"))
    directs: list[str] = Field(default_factory=list, description=(
        "agents it may give a piece of work in a chat of its own, with the tool `open_thread`; `own`: also those the "
        "person made (default: itself)"))
    hands_on_to: list[str] = Field(default_factory=list, description=(
        "agents it may give a person's question to, as it stands, who then answer it in the same chat in its place "
        "(tool `hand_on`, there by itself)"))
    ask_user: bool | None = Field(default=None, description=(
        "may it stop to ask the person (default: orchestrators may)"))
    approval: list[str] = Field(default_factory=list, description="tools that wait for the person's approval")
    labels: dict[str, str] = Field(default_factory=dict, description=(
        "names shown to people: `name` for the agent, a tool's name for a tool"))
    features: Features | None = Field(default=None, description=(
        "switches of this agent; what the app switched off stays off"))
    as_tool: AsTool | None = Field(default=None, description=(
        "its name and answer when it is given to other code as a tool"))
    middleware: list[Any] = Field(default_factory=list, description=(
        "LangChain middleware: import paths, each optionally with arguments"))
    context: dict[str, Any] | None = Field(default=None, description="this agent's own `context:` settings")
    definitions: list[str] = Field(default_factory=list, description=(
        "headings of the pack's definitions.md its prompt carries"))
    lessons: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]] = Field(
        default_factory=list, max_length=12, description=(
            "short lines on how to work, learned from answers that were wrong (`keystone improve` writes them)"))

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if value and not value.replace("_", "").replace("-", "").isalnum():
            raise ValueError("an agent name is letters, digits, '_' and '-'")
        return value

    @field_validator("slow", mode="before")
    @classmethod
    def _slow_names(cls, value: Any) -> Any:
        return {"tools": value} if isinstance(value, list) else value

    @field_validator("research", mode="before")
    @classmethod
    def _research(cls, value: Any) -> Any:
        return switched(value)

    @field_validator("computer", mode="before")
    @classmethod
    def _one_part(cls, value: Any) -> Any:
        return [value] if isinstance(value, str) else value

    @property
    def label(self) -> str:
        return self.labels.get("name") or self.name.replace("_", " ").title()

    def tool_names(self) -> list[str]:
        """The names of tools given by name (`query`, `{web_search: {...}}`)."""
        names = []
        for ref in self.tools:
            if isinstance(ref, str):
                names.append(ref)
            elif isinstance(ref, dict) and len(ref) == 1:
                names.append(next(iter(ref)))
        return names

    @property
    def ending(self) -> AnswerSettings | ReportSettings | None:
        """What it hands back and how that is checked, for the kinds that keystone checks."""
        return None

    @property
    def ends_in_text(self) -> bool:
        """Whether it ends by writing text instead of submitting fields."""
        return self.ending is not None and self.ending.schema_ == PLAIN

    @property
    def checks_figures(self) -> bool:
        """Whether a figure it types is refused, so that it needs a way to work one out."""
        return self.ending is not None and self.ending.checks.get("figures", "off") != "off"


class WorkerSpec(AgentSpec):
    kind: Literal["worker"] = Field(default="worker", description="does the work with its tools")
    report: ReportSettings = Field(default_factory=ReportSettings, description=(
        "what it hands back and how that is checked"))
    handoff: bool = Field(default=True, description="may it pass the question to another member")

    @model_validator(mode="before")
    @classmethod
    def _report_text(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("report"), str):
            data = {**data, "report": {"schema": data["report"]}}
        return data

    @property
    def ending(self) -> ReportSettings:
        return self.report


class MemberRef(SpecPart):
    agent: Any = Field(description="an agent's name")
    call_prefix: str | None = Field(default=None, description=(
        "what this member's calls are named after (default: from its name)"))
    max_parallel: int | None = Field(default=None, description="calls to this member at once")

    @property
    def name(self) -> str:
        return self.agent if isinstance(self.agent, str) else self.agent.name


class OrchestratorSpec(AgentSpec):
    kind: Literal["orchestrator"] = Field(default="orchestrator", description=(
        "gives work to its members and writes the answer"))
    members: list[Any] = Field(default_factory=list, description=(
        "names of agents, or `{agent, call_prefix, max_parallel}`"))
    planning: Planning = Field(default="auto", description="`off`, `auto` (it decides) or `always`")
    plan: PlanSettings = Field(default_factory=PlanSettings, description="how it plans")
    router: RouterSettings | None = Field(default=None, description=(
        "a fast way to the one member a first question is plainly for"))
    answer: AnswerSettings = Field(default_factory=AnswerSettings, description=(
        "what it answers and how that is checked"))
    together: Together | None = Field(default=None, description=(
        "how its members work with each other and are asked again: `ask_again`, `notes`, `board` (default: none)"))
    workflow: WorkflowSettings | None = Field(default=None, description=(
        "the tool `run_phases`: the same work for each of many things, written down in phases and run by code; `true` "
        "or with settings (default: none)"))
    max_depth: int = Field(default=4, description="levels its team may nest")
    max_parallel: int = Field(default=4, description="members at work at once")

    @model_validator(mode="before")
    @classmethod
    def _answer_text(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("answer"), str):
            data = {**data, "answer": {"schema": data["answer"]}}
        return data

    @property
    def ending(self) -> AnswerSettings:
        return self.answer

    @field_validator("workflow", mode="before")
    @classmethod
    def _workflow(cls, value: Any) -> Any:
        return switched(value)

    @field_validator("members", mode="before")
    @classmethod
    def _members(cls, value: Any) -> Any:
        return [MemberRef(agent=m) if isinstance(m, str | AgentSpec) else m for m in (value or [])]

    def member_refs(self) -> list[MemberRef]:
        return [m if isinstance(m, MemberRef) else MemberRef.model_validate(m) for m in self.members]


class RemoteSpec(AgentSpec):
    kind: Literal["remote"] = Field(default="remote", description="an agent elsewhere, reached over A2A")
    a2a: A2ABinding = Field(description="where it is")


class GraphSpec(AgentSpec):
    kind: Literal["graph"] = Field(default="graph", description="any LangGraph graph")
    graph: Any = Field(description="a compiled graph or a function that makes one, as pkg.mod:name")
    input: dict[str, str] = Field(default_factory=lambda: {"need": "messages"}, description=(
        "which key of its state takes the question"))
    output: dict[str, str] = Field(default_factory=lambda: {"report": "messages"}, description=(
        "which key of its state holds the result"))


SPEC_TYPES: dict[str, type[AgentSpec]] = {
    "worker": WorkerSpec, "orchestrator": OrchestratorSpec, "remote": RemoteSpec, "graph": GraphSpec,
}


Worker = WorkerSpec
Orchestrator = OrchestratorSpec


def Remote(name: str, url: str, *, description: str = "", **binding: Any) -> RemoteSpec:
    """A remote agent reached over A2A, usable as a member. `binding` is `A2ABinding`'s: auth, headers, timeout, …"""
    return RemoteSpec(name=name, description=description, a2a=A2ABinding.model_validate({"url": url, **binding}))


def Graph(name: str, graph: Any, *, description: str = "", **fields: Any) -> GraphSpec:
    """Any LangGraph graph (or an import path to one, or a factory) as a member."""
    return GraphSpec(name=name, graph=graph, description=description, **fields)


def parse_spec(name: str, data: dict[str, Any]) -> AgentSpec:
    """A spec from its YAML mapping (the name comes from the mapping's key)."""
    kind = data.get("kind")
    if kind not in SPEC_TYPES:
        raise ValueError(f"kind must be one of {', '.join(SPEC_TYPES)} (got {kind!r})")
    return SPEC_TYPES[kind].model_validate({**data, "name": data.get("name") or name})
