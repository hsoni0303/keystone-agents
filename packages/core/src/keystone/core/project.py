"""A keystone project: `keystone.yaml` (plus files under `agents/`, `knowledge/`, `workspaces/`), its packs, and the
environment. Each top-level section is validated by the area that owns it, registered by name in `SECTIONS`; a plug-in
can add its own section with `register_section`."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from keystone.core import yamlio
from keystone.core.errors import ConfigError, KeystoneError, Location, Problem
from keystone.core.features import Features
from keystone.core.pack import Pack, load_pack, merge_packs
from keystone.core.plugins import import_modules, import_object, load_entry_points
from keystone.core.settings import RuntimeSettings, as_settings, deep_merge, environment, overrides, resolve_values
from keystone.core.specs import AgentSpec, parse_spec
from keystone.core.typed_secrets import typed_secrets

SPLIT_DIRS = ("agents", "knowledge", "workspaces")

SECTIONS: dict[str, Any] = {
    "a2a": "keystone.a2a.config:A2AConfig",
    "artifacts": "keystone.artifacts.config:ArtifactsConfig",
    "knowledge": "keystone.rag.config:KnowledgeSection",
    "models": "keystone.models.config:ModelsSection",
    "mcp": "keystone.mcp.config:McpSection",
    "evals": "keystone.evals.config:EvalsConfig",
    "files": "keystone.documents.config:FilesConfig",
    "folder": "keystone.folder.config:FolderConfig",
    "improve": "keystone.improve.config:ImproveConfig",
    "binders": "keystone.binders.config:BindersConfig",
    "brief": "keystone.brief.config:BriefConfig",
    "channels": "keystone.channels.config:ChannelsConfig",
    "chat_apps": "keystone.chat_apps.config:ChatAppsConfig",
    "notes": "keystone.notes.config:NotesConfig",
    "notices": "keystone.notices.config:NoticesConfig",
    "own_agents": "keystone.own_agents.config:OwnAgentsConfig",
    "preferences": "keystone.preferences.config:PreferencesConfig",
    "shares": "keystone.shares.config:SharesConfig",
    "skills": "keystone.skills.config:SkillsConfig",
    "todos": "keystone.todos.config:TodosConfig",
    "connectors": "keystone.connectors.config:ConnectorsConfig",
    "computer": "keystone.computer.config:ComputerConfig",
    "context": "keystone.context.config:ContextConfig",
    "depth": "keystone.core.depth:DepthSection",
    "memory": "keystone.memory.config:MemoryConfig",
    "sandbox": "keystone.sandbox.config:SandboxConfig",
    "observability": "keystone.observability.config:ObservabilityConfig",
    "requests": "keystone.agents.requests:RequestsConfig",
    "approvals": "keystone.agents.rules:ApprovalsConfig",
    "server": "keystone.server.config:ServerConfig",
    "spending": "keystone.agents.spending:SpendingConfig",
    "standing": "keystone.standing.config:StandingConfig",
    "storage": "keystone.storage.config:StorageConfig",
    "voice": "keystone.voice.config:VoiceConfig",
    "web": "keystone.tools.config:WebConfig",
}


def register_section(name: str, model: Any) -> None:
    """Add a top-level `keystone.yaml` section validated by `model` (a type or an import path)."""
    SECTIONS[name] = model


def section_type(name: str) -> Any:
    model = SECTIONS[name]
    if isinstance(model, str):
        model = import_object(model)
        SECTIONS[name] = model
    return model


class ProjectConfig(BaseModel):
    """The core of `keystone.yaml`; every other top-level key is a registered section."""

    model_config = ConfigDict(extra="allow", arbitrary_types_allowed=True)

    version: Literal[1] = Field(default=1, description="the format of this file")
    default_model: str | None = Field(default=None, description=(
        "the model of agents that name none (default: the first)"))
    packs: list[str] = Field(default_factory=list, description="folders with a domain's words and rules")
    agents: dict[str, Any] = Field(default_factory=dict, description="the agents, by name")
    entry: list[str] = Field(default_factory=list, description=(
        "agents people talk to (default: the first that no other agent has as a member)"))
    features: Features = Field(default_factory=Features, description="switches for the whole app")
    plugins: list[str] = Field(default_factory=list, description=(
        "modules to import first: importing one registers its parts"))
    tools: dict[str, Any] = Field(default_factory=dict, description=(
        "tools of your own by name: `{import: pkg.mod:obj}`, optionally with what it does (`kind`, `risk`, …)"))


@dataclass
class Project:
    root: Path
    config: ProjectConfig
    agents: dict[str, AgentSpec]
    sections: dict[str, Any]
    pack: Pack | None
    file: Path | None = None
    lines: yamlio.LineMap = field(default_factory=yamlio.LineMap)
    problems: list[Problem] = field(default_factory=list)

    def section(self, name: str) -> Any:
        """A section's validated value; its defaults when the file doesn't set it."""
        if name not in self.sections:
            self.sections[name] = TypeAdapter(section_type(name)).validate_python({})
        return self.sections[name]


def settings_of[T: BaseModel](model: type[T], name: str, project: Project | None,
                              given: T | Mapping[str, Any] | None = None) -> tuple[T, bool]:
    """The settings of a feature that is on when it has a section, and whether it has: those `given`, or else the
    project's section of that name."""
    if given is None and project is not None:
        given = project.sections.get(name)
    return as_settings(model, given), given is not None


def _merge_split_files(root: Path, data: dict[str, Any], lines: yamlio.LineMap) -> dict[str, Any]:
    for folder in SPLIT_DIRS:
        directory = root / folder
        if not directory.is_dir():
            continue
        for file in sorted(directory.glob("*.y*ml")):
            part, part_lines = yamlio.load(file)
            if not isinstance(part, dict):
                continue
            section = part.get(folder, part)
            data.setdefault(folder, {})
            for key, value in section.items():
                data[folder][key] = value
            lines.merged(part_lines, (folder,) if folder not in part else ())
    return data


def field_problems(exc: ValidationError, lines: yamlio.LineMap, prefix: tuple[str | int, ...]) -> list[Problem]:
    """What pydantic found wrong with a part of a project, each at its place."""
    out = []
    for err in exc.errors():
        loc = tuple(p for p in err["loc"] if p not in ("worker", "orchestrator", "remote", "graph"))
        fix = "remove it, or check its spelling" if err["type"] == "extra_forbidden" else None
        out.append(Problem(code="config.invalid", message=f"{'.'.join(map(str, prefix + loc))}: {err['msg']}",
                           fix=fix, location=lines.locate(prefix + loc)))
    return out


def _validate_agents(raw: dict[str, Any], lines: yamlio.LineMap, problems: list[Problem]) -> dict[str, AgentSpec]:
    agents: dict[str, AgentSpec] = {}
    for name, spec in raw.items():
        if not isinstance(spec, dict):
            problems.append(Problem(code="config.invalid", message=f"agents.{name} must be a mapping",
                                    location=lines.locate(("agents", name))))
            continue
        try:
            agents[name] = parse_spec(name, spec)
        except ValidationError as exc:
            problems += field_problems(exc, lines, ("agents", name))
        except ValueError as exc:
            problems.append(Problem(code="config.invalid", message=f"agents.{name}: {exc}",
                                    location=lines.locate(("agents", name, "kind"))))
    return agents


def _load_plugins(cfg: ProjectConfig, root: Path, lines: yamlio.LineMap, problems: list[Problem]) -> None:
    """Installed plug-ins, then the modules the project names: both before anything looks a part or a section up. The
    project's own folder is importable."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        load_entry_points()
        import_modules(cfg.plugins)
    except KeystoneError as exc:
        problems.append(exc.as_problem().model_copy(update={"location": lines.locate(("plugins",))}))


def _validate_sections(cfg: ProjectConfig, lines: yamlio.LineMap, problems: list[Problem]) -> dict[str, Any]:
    sections: dict[str, Any] = {}
    for name, value in (cfg.model_extra or {}).items():
        if name not in SECTIONS:
            problems.append(Problem(code="config.unknown_key", message=f"unknown top-level key '{name}'",
                                    fix=f"known keys: {', '.join(sorted([*ProjectConfig.model_fields, *SECTIONS]))}",
                                    location=lines.locate((name,))))
            continue
        try:
            sections[name] = TypeAdapter(section_type(name)).validate_python(value or {})
        except ValidationError as exc:
            problems += field_problems(exc, lines, (name,))
        except KeystoneError as exc:
            problems.append(exc.as_problem())
    return sections


def _typed_secrets(made: dict[str, Any], written: dict[str, Any], lines: yamlio.LineMap) -> list[Problem]:
    return [Problem(code="config.typed_secret", severity="warning", location=lines.locate(path),
                    message=f"{'.'.join(map(str, path))}: a secret is typed into the file, for all who can read it",
                    fix="write env:NAME there and put it in the environment or .env, or secret:name and a file; if "
                        "others have seen the file, change the secret itself too")
            for path in sorted(typed_secrets(made, written), key=str)]


def from_data(data: dict[str, Any], *, root: Path | None = None, lines: yamlio.LineMap | None = None,
              env: dict[str, str] | None = None, file: Path | None = None, strict: bool = True) -> Project:
    """A project from already-read config data."""
    root = (root or Path.cwd()).resolve()
    lines = lines or yamlio.LineMap(str(file) if file else None)
    env = env if env is not None else environment(root / ".env")
    problems: list[Problem] = []
    written = data or {}
    data = deep_merge(written, overrides(env))
    env_problems: list[tuple[tuple[str | int, ...], Problem]] = []
    data = resolve_values(data, env, RuntimeSettings().secrets_dir, problems=env_problems)
    problems += [p.model_copy(update={"location": lines.locate(path)}) for path, p in env_problems]
    try:
        cfg = ProjectConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError("keystone.yaml is invalid", problems=field_problems(exc, lines, ())) from exc
    _load_plugins(cfg, root, lines, problems)
    agents = _validate_agents(cfg.agents, lines, problems)
    sections = _validate_sections(cfg, lines, problems)
    if file:
        problems += _typed_secrets({**sections, "agents": agents}, written, lines)
    packs = []
    for i, pack_path in enumerate(cfg.packs):
        try:
            packs.append(load_pack(root / pack_path))
        except ConfigError as exc:
            problems += exc.problems or [exc.as_problem().model_copy(update={"location": lines.locate(("packs", i))})]
    project = Project(root=root, config=cfg, agents=agents, sections=sections, pack=merge_packs(packs), file=file,
                      lines=lines, problems=problems)
    errors = [p for p in problems if p.severity == "error"]
    if strict and errors:
        raise ConfigError(f"{file or 'config'} has {len(errors)} problem(s)", problems=errors)
    return project


def load_project(path: str | Path | None = None, *, strict: bool = True, changes: dict[str, Any] | None = None
                 ) -> Project:
    """Load `keystone.yaml` (or the file `KEYSTONE_PROJECT` names), merged with split files and the environment.
    `changes`: other settings in the place of the file's, to try them out."""
    file = Path(path) if path else RuntimeSettings().project
    if file.is_dir():
        file = file / "keystone.yaml"
    file = file.resolve()
    data, lines = yamlio.load(file)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{file} must be a mapping", location=Location(file=str(file), line=1))
    data = deep_merge(_merge_split_files(file.parent, data, lines), changes or {})
    return from_data(data, root=file.parent, lines=lines, file=file, strict=strict)
