"""The parts of LangChain and Deep Agents an agent asks for, as they are: file tools and a shell over a store of its
choice, skills, sub-agents, text summaries, and any middleware by its import path. keystone's own parts are the default
and stay unless the agent's settings turn them off; what these tools return is held and checked like any other's."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deepagents.backends import CompositeBackend, FilesystemBackend, StateBackend, StoreBackend
from deepagents.backends.protocol import (
    BackendProtocol,
    GlobResult,
    GrepResult,
    LsResult,
    ReadResult,
)
from deepagents.middleware import (
    DEEPAGENTS_DEFAULT_SUMMARY_PROMPT,
    FilesystemMiddleware,
    FilesystemPermission,
    SkillsMiddleware,
    SubAgent,
    SubAgentMiddleware,
    SummarizationMiddleware,
)
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langgraph.runtime import Runtime

from keystone.context.config import SummarySettings
from keystone.core.errors import ConfigError, KeystoneError, Location, Problem
from keystone.core.pack import Pack
from keystone.core.plugins import ImplSpec, build_impl, import_object
from keystone.core.principal import DEFAULT_WORKSPACE
from keystone.core.run import current
from keystone.core.specparts import Filesystem
from keystone.core.specs import AgentSpec
from keystone.core.tooling import with_meta

SKILLS = "/skills/"
ALL = ("ls", "read_file", "write_file", "edit_file", "delete", "glob", "grep", "execute")
CHANGES = ("write_file", "edit_file", "delete")
"""The file tools that change files."""
SHELLS = ("sandbox", "computer")
"""Where commands can be run, away from this machine."""
KEEP_IDS = ("Results are held under ids (p1, r2, web1.q1): for each one still needed, write its id exactly and what it "
            "holds, and never retype its figures.")

Models = Callable[[Any], BaseChatModel]


def _own_files(runtime: Runtime[Any]) -> tuple[str, ...]:
    """A person's files in the store: nobody else's agent sees them, nor that of the same name in another workspace."""
    person = current(runtime).principal
    own = _plain(person.user_id) or "nobody"
    return ("files", own if person.workspace == DEFAULT_WORKSPACE else f"{own}~~{_plain(person.workspace)}")


def _plain(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_@+" else f"~{ord(c):x}" for c in name)


class _Shelf(BackendProtocol):
    """The folder the skills stand in: it holds nothing itself."""

    def ls(self, path: str) -> LsResult:
        return LsResult(entries=[])

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> ReadResult:
        return ReadResult(error=f"there is no file '{file_path}'")

    def glob(self, pattern: str, path: str | None = None) -> GlobResult:
        return GlobResult(matches=[])

    def grep(self, pattern: str, path: str | None = None, glob: str | None = None, **_: Any) -> GrepResult:
        return GrepResult(matches=[])


def skill_folders(spec: AgentSpec, pack: Pack | None, root: Path) -> dict[str, Path]:
    """The agent's skills by name: a skill of the pack, a folder with a SKILL.md, or a folder of such folders."""
    known = {p.name: p for p in pack.skills} if pack is not None else {}
    found: dict[str, Path] = {}
    for ref in spec.skills:
        folder = known.get(ref) or (root / ref).resolve()
        inside = [folder] if (folder / "SKILL.md").is_file() else sorted(p.parent for p in folder.glob("*/SKILL.md"))
        if not inside:
            raise ConfigError(f"{spec.name}: no skill '{ref}'", fix="name a skill of the pack, a folder with a "
                              "SKILL.md, or a folder of such folders")
        found |= {p.name: p for p in inside}
    return found


def library_problems(agents: Mapping[str, AgentSpec], pack: Pack | None, root: Path) -> list[Problem]:
    """Skills that aren't there and middleware that can't be imported, found before anyone asks a question."""
    found = []
    for name, spec in agents.items():
        try:
            skill_folders(spec, pack, root)
            for ref in spec.middleware:
                if isinstance(ref, str | Mapping):
                    import_object(ref if isinstance(ref, str) else ImplSpec.model_validate(ref).impl)
        except (KeystoneError, ValueError) as exc:
            found.append(Problem(code="agents.library", severity="error", message=f"{name}: {exc}",
                                 location=Location(path=f"agents.{name}")))
    return found


@dataclass
class LibraryParts:
    """What one agent takes from the libraries, over one set of files."""

    spec: AgentSpec
    models: Models
    root: Path
    pack: Pack | None = None
    sandbox: BackendProtocol | None = None
    """The chat's sandbox, for `filesystem: sandbox`."""
    computer: BackendProtocol | None = None
    """The person's computer, for `filesystem: computer`; None when `terminal` is switched off."""
    summaries: SummarySettings = field(default_factory=SummarySettings)
    approvals: bool = True
    """Whether a person can be asked; without, a change that would wait for one isn't offered."""

    def __post_init__(self) -> None:
        self.skills = skill_folders(self.spec, self.pack, self.root)
        base = self._base(self.spec.filesystem or Filesystem())
        self.backend: BackendProtocol = CompositeBackend(base, {SKILLS: CompositeBackend(_Shelf(), {
            f"/{name}/": FilesystemBackend(folder) for name, folder in self.skills.items()})}) if self.skills else base

    def _base(self, files: Filesystem) -> BackendProtocol:
        if isinstance(files.backend, ImplSpec):
            made: BackendProtocol = build_impl(files.backend)
            return made
        if files.backend == "store":
            return StoreBackend(namespace=_own_files)
        if files.backend == "folder":
            return FilesystemBackend((self.root / str(files.path)).resolve())
        if files.backend == "sandbox":
            if self.sandbox is None:
                raise ConfigError(f"{self.spec.name}: no sandbox is set up for its files", fix="add `sandbox:`")
            return self.sandbox
        if files.backend == "computer" and self.computer is not None:
            return self.computer
        return StateBackend()

    def waits(self) -> list[str]:
        """The tools of these parts that wait for the person's approval."""
        files = self.spec.filesystem
        asked = CHANGES if files is not None and files.changes == "ask" else ()
        return [t for t in self.tools() if t in asked or t in self.spec.approval]

    def tools(self) -> list[str]:
        """The names of the file tools the agent gets."""
        files = self.spec.filesystem
        if files is None:
            return ["read_file"] if self.skills or self.summaries.enabled else []
        if files.backend == "computer" and self.computer is None:
            return []
        locked = files.changes == "never" or (files.changes == "ask" and not self.approvals)
        wanted = files.tools or ALL
        return [t for t in wanted if not (locked and t in (*CHANGES, "execute"))
                and (t != "execute" or not isinstance(files.backend, str) or files.backend in SHELLS)]

    def outside_files(self) -> list[str]:
        """The tools that change files kept outside the chat."""
        files = self.spec.filesystem
        inside = files is None or files.backend in ("state", *SHELLS)
        return [] if inside else [t for t in self.tools() if t in (*CHANGES, "execute")]

    def files(self) -> list[AgentMiddleware[Any, Any, Any]]:
        """The file tools: those the agent asked for, or only reading where its skills or summaries lie in files."""
        tools: Any = self.tools()
        if not tools:
            return []
        locked = [FilesystemPermission(["write"], [f"{SKILLS}**"], "deny")] if self.skills else None
        # large results are set aside by keystone's own `offload`, where they can still be cited
        return [FilesystemMiddleware(backend=self.backend, tools=tools, tool_token_limit_before_evict=None,
                                     permissions=locked)]

    def skilled(self) -> list[AgentMiddleware[Any, Any, Any]]:
        return [SkillsMiddleware(backend=self.backend, sources=[SKILLS])] if self.skills else []

    def subagents(self, tools: Mapping[str, Any], inside: Callable[[list[Any]], list[Any]]
                  ) -> list[AgentMiddleware[Any, Any, Any]]:
        """Deep Agents' `task` tool. Its sub-agents work over the agent's files, with the tools named for each (or all
        of the agent's own) and what `inside` gives every agent."""
        made: list[SubAgent] = []
        for sub in self.spec.subagents:
            unknown = [t for t in sub.tools or [] if t not in tools]
            if unknown:
                raise ConfigError(f"{self.spec.name}: its sub-agent '{sub.name}' names tools the agent doesn't have: "
                                  f"{', '.join(unknown)}")
            own = [tools[t] for t in (sub.tools if sub.tools is not None else tools)]
            made.append(SubAgent(
                name=sub.name, description=sub.description, system_prompt=sub.prompt, mode=sub.mode,
                model=self.models(sub.model or self.spec.model),
                tools=own, middleware=[*self.files(), *inside(own)]))
        if not made:
            return []
        middleware = SubAgentMiddleware(backend=self.backend, subagents=made)
        middleware.tools = [with_meta(t, returns="report") for t in middleware.tools]
        return [middleware]

    def summary(self, room: int) -> list[AgentMiddleware[Any, Any, Any]]:
        """Deep Agents' text summary of what lies further back. The messages themselves stay in the chat's state, and
        their full text in a file the agent can read."""
        settings = self.summaries
        if not settings.enabled:
            return []
        made: AgentMiddleware[Any, Any, Any] = (PerQuestion if settings.of == "question" else SummarizationMiddleware)(
            model=self.models(self.spec.model), backend=self.backend,
            trigger=("tokens", int(room * settings.at_share)), keep=("tokens", int(room * settings.keep_share)),
            summarizer=self.models(settings.model or self.spec.model),
            summary_prompt=settings.prompt or DEEPAGENTS_DEFAULT_SUMMARY_PROMPT.replace(
                "\n<messages>\n", f"\n{KEEP_IDS}\n\n<messages>\n", 1))
        return [made]

    def middleware(self, ref: Any) -> AgentMiddleware[Any, Any, Any]:
        """One of the agent's `middleware:`: an object, an import path, or `{impl, config}`. A middleware that takes a
        model or a backend gets the agent's own unless its config names another."""
        if isinstance(ref, AgentMiddleware):
            return ref
        if isinstance(ref, str | Mapping | ImplSpec):
            spec = ImplSpec(impl=ref) if isinstance(ref, str) else ImplSpec.model_validate(ref)
            target = import_object(spec.impl)
        else:
            spec, target = ImplSpec(impl=str(ref)), ref
        made = target(**self._arguments(target, spec.config)) if callable(target) else target
        if not isinstance(made, AgentMiddleware):
            raise ConfigError(f"{self.spec.name}: {spec.impl} is not an AgentMiddleware",
                              fix="give the import path of a middleware class, or of a function that makes one")
        return made

    def _arguments(self, target: Any, config: dict[str, Any]) -> dict[str, Any]:
        takes = inspect.signature(target).parameters
        given = dict(config)
        for name in ("model", "summarizer"):
            if name in takes and isinstance(given.get(name), str):
                given[name] = self.models(given[name])
        if "model" in takes and "model" not in given:
            given["model"] = self.models(self.spec.model)
        if "backend" in takes and "backend" not in given:
            given["backend"] = self.backend
        for name, value in given.items():  # YAML has lists where the libraries want pairs: trigger: [tokens, 4000]
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and isinstance(
                    value[1], int | float):
                given[name] = (value[0], value[1])
        return given


class PerQuestion(SummarizationMiddleware):
    """A summary of the running question only: what earlier questions leave is carried by keystone's own records."""

    @property
    def name(self) -> str:
        return "PerQuestionSummary"

    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return {"_summarization_event": None} if state.get("_summarization_event") else None
