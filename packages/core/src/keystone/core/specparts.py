"""The sections of an agent's description: its limits, how it ends, its files, how others reach it."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from keystone.core.plugins import ImplSpec
from keystone.core.principal import Effort
from keystone.core.settings import Given, Off, Secret

CheckMode = Annotated[Literal["send_back", "log", "off"], Off]
FileTool = Literal["ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep", "execute"]
AnswerPart = Literal["points", "sections", "key_figures", "compared", "tables", "next_steps", "scope"]
OWN_ANSWER = "keystone.Answer"
USUAL_PARTS: list[AnswerPart] = ["compared", "tables"]
"""What an answer may hold besides its summary, unless a project says otherwise."""
Planning = Annotated[Literal["off", "auto", "always"], Off]

ORCHESTRATOR_CHECKS: dict[str, CheckMode] = {
    "references": "send_back", "figures": "send_back", "names": "send_back", "counts": "send_back",
    "caveats": "send_back", "claims": "send_back", "comparisons": "send_back", "addresses": "send_back",
    "reconcile": "send_back", "rescoped": "send_back", "done": "send_back",
    "dates": "log", "plan": "send_back", "length": "log",
}
WORKER_CHECKS: dict[str, CheckMode] = {"references": "send_back", "figures": "send_back", "names": "send_back",
                                      "counts": "send_back", "caveats": "send_back", "claims": "send_back",
                                      "comparisons": "send_back", "addresses": "send_back", "done": "send_back"}


class SpecPart(BaseModel):
    """Part of what an agent's YAML says."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True, populate_by_name=True)


def _checks(value: Any) -> Any:
    """`[references, figures]` means those checks send back; a mapping gives each its mode."""
    if isinstance(value, list):
        return dict.fromkeys(value, "send_back")
    return value


class Limits(SpecPart):
    tool_calls: int | None = Field(default=60, description=(
        "tool calls the agent may make for one request; then it answers with what it has"))
    model_calls: int | None = Field(default=40, description="the same for its model calls")
    wall_seconds: float | None = Field(default=900, description=(
        "seconds a question may take, the whole team's work together; then it answers with what it has"))
    cost: float | None = Field(default=None, gt=0, description=(
        "what the model calls of a question may cost, the whole team's together, in the project's currency (each "
        "model needs its `price`); then the person is asked whether to go on"))
    tokens: int | None = Field(default=None, gt=0, description=(
        "the same limit in tokens, those read and those written together"))
    tools: dict[str, Annotated[int, Field(ge=0)]] = Field(default_factory=dict, description=(
        "calls of single tools for one request, `{web_search: 6}`; several names, separated by commas, share one "
        "limit. More are not made, and the agent works with what it holds"))


class Guarantees(SpecPart):
    """What an agent's model sees. Which checks its answer goes through is set in `answer.checks` or `report.checks`."""

    data_to_model: Literal["summary", "rows"] = Field(default="summary", description=(
        "`summary`: the model sees what a large result holds and cites it by reference; `rows`: it sees every row"))


PLAIN = "text"
"""The schema of an agent that ends by writing plain text."""


class RubricSettings(SpecPart):
    """What a good answer has, checked by another model before it goes out."""

    criteria: list[str | ImplSpec] = Field(min_length=1, max_length=10, description=(
        "one thing each, in plain words (`It says when the loan ends.`); also a rubric of keystone's by its name, your "
        "own as a markdown file, or a judge of your own as `{impl: pkg.mod:Judge}`"))
    model: str | None = Field(default=None, description="the model that grades (default: the default model)")
    most: int = Field(default=2, ge=0, description=(
        "how often what is not met goes back before the answer goes out with it written under it"))


class SourceSettings(SpecPart):
    """Whether what is taken from a page or a document stands there, checked by another model before it goes out."""

    model: str | None = Field(default=None, description="the model that compares (default: the default model)")
    most: int = Field(default=2, ge=0, description=(
        "how often a statement that its source doesn't make goes back before the answer goes out with that under it"))


def switched(value: Any) -> Any:
    """`true` means its defaults, `false` that it is off."""
    return ({} if value else None) if isinstance(value, bool) else value


def _criteria(value: Any) -> Any:
    return {"criteria": value} if isinstance(value, list) else value


class AnswerSettings(SpecPart):
    schema_: Any = Field(default=OWN_ANSWER, alias="schema", description=(
        "the answer's model: `keystone.Answer`, your own as pkg.mod:Class, or `text` for plain text"))
    parts: list[AnswerPart] | None = Field(default_factory=USUAL_PARTS.copy, description=(
        "what an answer may hold besides its summary; `[]` for the summary alone, `null` for every part. What the "
        "reader has to know, the caveats and what was not covered, always stays"))
    checks: dict[str, CheckMode] = Field(default_factory=lambda: dict(ORCHESTRATOR_CHECKS), description=(
        "each check's mode: `send_back`, `log` or `off`; a list means those checks send back"))
    attempts: int = Field(default=2, ge=0, description=(
        "how often an answer is sent back before it goes out with what is wrong written under it"))
    refused: Literal["mark", "leave_out"] = Field(default="mark", description=(
        "what becomes of what is still refused after that: `mark` writes under the answer what is not certain, "
        "`leave_out` takes those sentences out, and the answer says how many went"))
    max_chars: int | None = Field(default=6000, description=(
        "the longest answer the `length` check lets pass; null: any"))
    rubric: RubricSettings | None = Field(default=None, description=(
        "what a good answer has, graded by another model; a list means those criteria"))
    sources: SourceSettings | None = Field(default=None, description=(
        "each statement that cites a page or a document is compared with what stands there; `true` for its defaults"))

    _on = field_validator("sources", mode="before")(switched)
    _norm = field_validator("checks", mode="before")(_checks)
    _listed = field_validator("rubric", mode="before")(_criteria)

    @model_validator(mode="after")
    def _parts_of_ours(self) -> AnswerSettings:
        if self.parts not in (None, USUAL_PARTS) and self.schema_ != OWN_ANSWER:
            raise ValueError("`parts` chooses among those of keystone.Answer; an answer model of your own has the "
                             "fields you give it")
        return self


class ReportSettings(SpecPart):
    schema_: Any = Field(default="keystone.Report", alias="schema", description=(
        "the report's model: `keystone.Report`, your own as pkg.mod:Class, or `text` for plain text"))
    checks: dict[str, CheckMode] = Field(default_factory=lambda: dict(WORKER_CHECKS), description="as for an answer")
    attempts: int = Field(default=2, ge=0, description="as for an answer")
    refused: Literal["mark", "leave_out"] = Field(default="mark", description="as for an answer")
    rubric: RubricSettings | None = Field(default=None, description="as for an answer")
    sources: SourceSettings | None = Field(default=None, description="as for an answer")

    _on = field_validator("sources", mode="before")(switched)
    _norm = field_validator("checks", mode="before")(_checks)
    _listed = field_validator("rubric", mode="before")(_criteria)


class PlanSettings(SpecPart):
    max_plans: int = Field(default=3, description="plans one question may make, the first included")


class RouterSettings(SpecPart):
    model: str | None = Field(default=None, description="the model that picks the member (default: the agent's own)")


class AdvisorSettings(SpecPart):
    """A stronger model the agent may ask how to go on. It reads the work so far and has no tools."""

    model: str = Field(description="the model that advises, a stronger one than the agent's own")
    most: int = Field(default=3, ge=1, description="how often the agent may ask it for one question")
    before_answer: bool = Field(default=True, description=(
        "have it look at the first draft of an answer that took tools, when the agent didn't ask it: weaker models "
        "seldom do by themselves"))
    effort: Effort | None = Field(default=None, description="how hard it thinks (default: as its own settings say)")


class McpBinding(SpecPart):
    server: str = Field(description="a name under `mcp:`")
    scopes: list[str] = Field(default_factory=list, description=(
        "the scopes asked of a server that sorts its tools by them"))
    tools: list[str] | None = Field(default=None, description="only these tools, by name (default: all it lists)")


class AsTool(SpecPart):
    name: str = Field(description="the tool's name")
    returns: Literal["text", "report"] = Field(default="text", description=(
        "the words alone, or the whole report as JSON"))
    description: str | None = Field(default=None, description="what it is for (default: the agent's own)")


class A2ABinding(SpecPart):
    model_config = ConfigDict(hide_input_in_errors=True)

    url: str = Field(description="the remote agent's address, the one its card is under")
    card: str | None = Field(default=None, description=(
        "where its card is, when that is not `<url>/.well-known/agent-card.json`"))
    auth: Literal["none", "principal", "service"] = Field(default="none", description=(
        "who asks it: nobody it knows, the person (their own token is passed on), or this app (`service:<secret>`)"))
    key: Secret | None = Field(default=None, description="the secret of `auth: service`, sent as a bearer token")
    headers: dict[str, Secret] = Field(default_factory=dict, description=(
        "more headers it wants with each request, such as the key it knows this app by"))
    trace: bool | None = Field(default=None, description=(
        "send the running trace's id (W3C `traceparent`) with each request, so that its work is seen in the same trace "
        "(default: to one that is asked as the person)"))
    timeout: float = Field(default=600, gt=0, description="seconds one request to it may take, all its work included")
    stream: bool = Field(default=True, description="read its work as it goes, when it can")
    http: Any = Field(default=None, description=(
        "your own httpx.AsyncClient, or what makes one, as pkg.mod:name: for a proxy, a client certificate, a test"))
    _agent: Any = PrivateAttr(default=None)
    """The client that reads its card once (`keystone.a2a`)."""

    @model_validator(mode="before")
    @classmethod
    def _service(cls, data: Any) -> Any:
        """`auth: service:<secret>` names the mode and the secret at once."""
        auth = data.get("auth") if isinstance(data, dict) else None
        if not isinstance(auth, str) or not auth.startswith("service:"):
            return data
        key = auth.removeprefix("service:")
        if isinstance(auth, Given):
            key = Given.of(auth.source.removeprefix("service:"), key)
        return {**data, "auth": "service", "key": key}

    @field_validator("url", "card")
    @classmethod
    def _address(cls, value: str | None) -> str | None:
        if value is not None and not re.match(r"https?://[^/@\s]+(/\S*)?$", value):
            raise ValueError("write it as https://host/path, without a name or a password in it")
        return value

    @model_validator(mode="after")
    def _keyed(self) -> A2ABinding:
        if (self.auth == "service") != bool(self.key and self.key.get_secret_value()):
            raise ValueError("`auth: service` and its secret go together: auth: service:env:NAME")
        return self


ToolRef = Any  # a registered name, {name: {settings}}, a LangChain tool or a function


class Filesystem(SpecPart):
    """Deep Agents' file tools, over files kept in: the chat's `state`, the person's `store`, a `folder` on this
    machine, the chat's own `sandbox`, or the person's `computer` (these two add the shell tool `execute`). `./notes`
    alone means that folder."""

    backend: Literal["state", "store", "folder", "sandbox", "computer"] | ImplSpec = Field(
        default="state", description="where the files are, or your own Deep Agents backend")
    path: str | None = Field(default=None, description="the folder")
    changes: Literal["ask", "allow", "never"] | None = Field(default=None, description=(
        "whether the agent may change files: after the person's approval, freely, or not at all (default: `ask` for a "
        "folder, `allow` for the others)"))
    tools: list[FileTool] | None = Field(default=None, description=(
        "only these of the file tools (default: all the backend has)"))

    @model_validator(mode="before")
    @classmethod
    def _short(cls, data: Any) -> Any:
        if data is True:
            return {}
        if isinstance(data, str):
            known = data in ("state", "store", "sandbox", "computer")
            return {"backend": data} if known else {"backend": "folder", "path": data}
        return data

    @model_validator(mode="after")
    def _whole(self) -> Filesystem:
        if (self.backend == "folder") != (self.path is not None):
            raise ValueError("a folder needs its `path`, and only a folder has one")
        if self.changes is None:
            self.changes = "ask" if self.backend == "folder" else "allow"
        return self


class SlowSettings(SpecPart):
    """Tools the agent does not wait for: it goes on, and reads what they bring once it is there."""

    tools: list[str] = Field(min_length=1, description="names of its tools that only read")
    after_seconds: float = Field(default=2.0, ge=0, description="how long a call is waited for first")


class SubAgentSettings(SpecPart):
    """One of Deep Agents' own sub-agents, reached through its `task` tool. A `member` is keystone's kind: it reports
    with checked figures."""

    name: str = Field(description="how the agent calls it")
    description: str = Field(description="what it is for")
    prompt: str = Field(default="", description="its instructions")
    model: str | None = Field(default=None, description="a named model (default: the agent's own)")
    tools: list[str] | None = Field(default=None, description="of the agent's own tools (default: all)")
    mode: Literal["isolated", "fork"] = Field(default="isolated", description=(
        "`isolated`: it sees only its task; `fork`: the conversation too"))
