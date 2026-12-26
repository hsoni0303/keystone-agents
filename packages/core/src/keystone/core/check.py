"""Checks across agent specs: what `keystone check` runs, and what the registry runs before an edit goes live."""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keystone.core import ids
from keystone.core.errors import Location, Problem, Severity, install
from keystone.core.specs import AgentSpec, OrchestratorSpec

OWN = "own"
"""In `directs`: the agents that the person made."""
Locate = Callable[[tuple[str | int, ...]], Location]


@dataclass
class Known:
    """What exists for specs to name. `None` means "not checked" (the area isn't loaded)."""

    tools: set[str] | None = None
    models: set[str] | None = None
    mcp_servers: set[str] | None = None
    checks: set[str] | None = None
    root: Path = field(default_factory=Path.cwd)


def flatten(agents: Iterable[AgentSpec]) -> dict[str, AgentSpec]:
    """Every agent by name, members given inline included."""
    out: dict[str, AgentSpec] = {}
    stack = list(agents)
    while stack:
        spec = stack.pop()
        if spec.name in out:
            continue
        out[spec.name] = spec
        if isinstance(spec, OrchestratorSpec):
            stack += [m.agent for m in spec.member_refs() if isinstance(m.agent, AgentSpec)]
    return out


def _problem(code: str, message: str, where: Location, fix: str | None = None) -> Problem:
    return Problem(code=code, message=message, location=where, fix=fix)


def _usable(prefix: str, taken: set[str]) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z_]*", prefix)) and prefix not in taken and ids.parse(f"{prefix}1") is None


def call_prefixes(spec: OrchestratorSpec) -> dict[str, str]:
    """Each member's call prefix: its explicit `call_prefix`, else its name's first word (`web_researcher` -> `web`),
    else its whole name, else the name with a suffix, so no two members share one and none is a result kind's."""
    out: dict[str, str] = {}
    taken = {m.call_prefix for m in spec.member_refs() if m.call_prefix}
    for member in spec.member_refs():
        if member.call_prefix:
            out[member.name] = member.call_prefix
            continue
        letters = re.sub(r"[^a-z_]", "", member.name.lower()).strip("_") or "call"
        candidates = [letters.split("_")[0], letters, f"{letters}_call"]
        prefix = next((c for c in candidates if _usable(c, taken)), f"{letters}_{len(out)}")
        out[member.name] = prefix
        taken.add(prefix)
    return out


def _check_members(name: str, spec: OrchestratorSpec, agents: dict[str, AgentSpec], locate: Locate) -> list[Problem]:
    problems = []
    seen: dict[str, str] = {}
    for i, member in enumerate(spec.member_refs()):
        where = locate(("agents", name, "members", i))
        if member.name not in agents:
            problems.append(_problem("agents.unknown_member", f"{name}: member '{member.name}' is not defined", where,
                                     f"define agents.{member.name}, or remove it from {name}.members"))
        if member.name == name:
            problems.append(_problem("agents.self_member", f"{name} lists itself as a member", where))
        if (prefix := member.call_prefix) is None:
            continue
        if not _usable(prefix, set()):
            problems.append(_problem("agents.call_prefix", f"{name}: call prefix '{prefix}' must be lower-case "
                                     "letters and not a result kind's prefix", where, "pick another word"))
        if prefix in seen:
            problems.append(_problem("agents.call_prefix", f"{name}: members '{seen[prefix]}' and '{member.name}' "
                                     f"share call prefix '{prefix}'", where, "set another call_prefix on one"))
        seen[prefix] = member.name
    if not spec.members:
        problems.append(_problem("agents.no_members", f"{name} is an orchestrator with no members",
                                 locate(("agents", name)), "add members, or make it a worker"))
    return problems


def _check_assistant(named: list[str], entry: list[str], locate: Locate) -> list[Problem]:
    """A person has one assistant, and talks to it."""
    problems = [_problem("agents.two_assistants", f"{' and '.join(named)} have `role: assistant`: a project has one",
                         locate(("agents", named[1], "role")), "leave it to one of them")] if len(named) > 1 else []
    return problems + [_problem("agents.assistant_no_entry", f"{name} is the assistant, and nobody can talk to it",
                                locate(("agents", name, "role")), f"add {name} to `entry:`")
                       for name in named if entry and name not in entry]


def _cycles(agents: dict[str, AgentSpec]) -> list[list[str]]:
    found: list[list[str]] = []
    state: dict[str, int] = {}

    def visit(name: str, path: list[str]) -> None:
        state[name] = 1
        spec = agents.get(name)
        if isinstance(spec, OrchestratorSpec):
            for member in spec.member_refs():
                if member.name not in agents:
                    continue
                if state.get(member.name) == 1:
                    found.append([*path[path.index(member.name):], member.name])
                elif member.name not in state:
                    visit(member.name, [*path, member.name])
        state[name] = 2

    for name in agents:
        if name not in state:
            visit(name, [name])
    return found


def using(tool: str, agents: Mapping[str, AgentSpec]) -> str:
    """The agents that name a tool, to say who a missing setup or package matters to."""
    return ", ".join(sorted(name for name, spec in agents.items() if tool in spec.tool_names()))


def not_installed(what: str, extra: str, *modules: str, severity: Severity = "error", where: Location | None = None
                  ) -> list[Problem]:
    """That what needs these modules of an extra lacks some here; nothing when all are there. `what`: who or what
    needs them, with its verb: "`mcp` needs"."""
    missing = [name for name in modules if importlib.util.find_spec(name) is None]
    return [Problem(code="extra.missing", message=f"{what} what is not installed here: {', '.join(missing)}",
                    fix=install(extra), severity=severity, location=where)] if missing else []


def tool_not_installed(tool: str, agents: Mapping[str, AgentSpec], extra: str, *modules: str,
                       severity: Severity = "error") -> list[Problem]:
    """The same for a tool, once an agent names it."""
    names = using(tool, agents)
    return not_installed(f"{names}: {tool} needs", extra, *modules, severity=severity) if names else []


def named_by(tools: Collection[str], agents: Mapping[str, AgentSpec]) -> bool:
    """Whether any agent names one of these tools: a feature is also on by its tools."""
    return any(not set(tools).isdisjoint(spec.tool_names()) for spec in agents.values())


def team(name: str, agents: dict[str, AgentSpec]) -> list[AgentSpec]:
    """The agent and everyone below it, once each."""
    found: dict[str, AgentSpec] = {}
    stack = [name]
    while stack:
        spec = agents.get(stack.pop())
        if spec is None or spec.name in found:
            continue
        found[spec.name] = spec
        if isinstance(spec, OrchestratorSpec):
            stack += [m.name for m in spec.member_refs()]
    return list(found.values())


def depth(name: str, agents: dict[str, AgentSpec], seen: frozenset[str] = frozenset()) -> int:
    """How deep a team nests below `name` (a worker is 0)."""
    spec = agents.get(name)
    if not isinstance(spec, OrchestratorSpec) or name in seen:
        return 0
    inner = [depth(m.name, agents, seen | {name}) for m in spec.member_refs() if m.name in agents]
    return 1 + max(inner, default=0)


def _check_tools(name: str, spec: AgentSpec, known: Known, locate: Locate) -> list[Problem]:
    problems = []
    tools = spec.tool_names()
    for i, tool in enumerate(tools):
        if known.tools is not None and tool not in known.tools:
            problems.append(_problem("agents.unknown_tool", f"{name}: no tool named '{tool}'",
                                     locate(("agents", name, "tools", i)),
                                     "check the name, register the tool, or install the extra that provides it"))
    for tool in spec.approval:
        if tool not in tools and not (spec.mcp or spec.filesystem or spec.middleware):
            problems.append(_problem("agents.approval_tool", f"{name}: approval names '{tool}', which it doesn't have",
                                     locate(("agents", name, "approval"))))
    return problems


def _check_checks(name: str, spec: AgentSpec, known: Known, locate: Locate) -> list[Problem]:
    if known.checks is None:
        return []
    ends = {part: getattr(spec, part).checks for part in ("answer", "report") if hasattr(spec, part)}
    return [_problem("agents.unknown_check", f"{name}: no check named '{check}'",
                     locate(("agents", name, part, "checks")), f"use some of: {', '.join(sorted(known.checks))}")
            for part, checks in ends.items() for check in checks if check not in known.checks]


def models_named(spec: AgentSpec) -> dict[tuple[str | int, ...], str]:
    """The models an agent names besides its default, by where it names them."""
    parts: dict[tuple[str | int, ...], Any] = {
        ("router",): getattr(spec, "router", None), ("advisor",): spec.advisor,
        ("research",): spec.research,
        **{(part, by): getattr(ends, by) for part in ("answer", "report") if (ends := getattr(spec, part, None))
           for by in ("rubric", "sources")},
        **{("subagents", i): sub for i, sub in enumerate(spec.subagents)}}
    found = {("model",): spec.model, **{(*where, "model"): part.model for where, part in parts.items() if part}}
    return {where: model for where, model in found.items() if isinstance(model, str)}


def _check_names(name: str, spec: AgentSpec, known: Known, locate: Locate) -> list[Problem]:
    problems = _check_tools(name, spec, known, locate) + _check_checks(name, spec, known, locate)
    problems += [_problem("agents.unknown_model", f"{name}: no model named '{model}'",
                          locate(("agents", name, *where)), f"define models.{model}")
                 for where, model in models_named(spec).items()
                 if known.models is not None and model not in known.models]
    if known.mcp_servers is not None and spec.mcp and spec.mcp.server not in known.mcp_servers:
        problems.append(_problem("agents.unknown_mcp", f"{name}: no MCP server named '{spec.mcp.server}'",
                                 locate(("agents", name, "mcp", "server")), f"define mcp.{spec.mcp.server}"))
    if is_prompt_file(spec.prompt) and not (known.root / str(spec.prompt)).is_file():
        problems.append(_problem("agents.prompt_missing", f"{name}: prompt file '{spec.prompt}' does not exist",
                                 locate(("agents", name, "prompt")), "create the file or fix the path"))
    return problems


def is_prompt_file(prompt: str | None) -> bool:
    """Whether a spec's `prompt` names a file (`prompts/lead.md`) rather than holding the text."""
    return bool(prompt) and "\n" not in str(prompt) and re.search(r"\.(md|txt)$", str(prompt)) is not None


def check_agents(agents: dict[str, AgentSpec], entry: list[str], known: Known | None = None,
                 locate: Locate | None = None) -> list[Problem]:
    """Every problem across the specs, at once."""
    known = known or Known()
    locate = locate or (lambda path: Location(path=".".join(map(str, path))))
    agents = flatten(agents.values()) | agents
    problems: list[Problem] = []
    for name in entry:
        if name not in agents:
            problems.append(_problem("agents.unknown_entry", f"entry agent '{name}' is not defined",
                                     locate(("entry",))))
    if not entry and len(agents) > 1:
        problems.append(Problem(code="agents.no_entry", severity="warning", location=locate(("entry",)),
                                message="no entry agents are named; every agent can be called directly",
                                fix="list the agents people talk to under `entry:`"))
    for name, spec in agents.items():
        if isinstance(spec, OrchestratorSpec):
            problems += _check_members(name, spec, agents, locate)
            if spec.router is not None and spec.planning == "always":
                problems.append(Problem(
                    code="agents.router_unused", severity="warning", location=locate(("agents", name, "router")),
                    message=f"{name}: a router hands a question to one member, and with `planning: always` all work "
                            "goes through a plan", fix="use `planning: auto`, or no router"))
            if (d := depth(name, agents)) > spec.max_depth:
                problems.append(_problem("agents.too_deep", f"{name}: its team nests {d} levels, over max_depth "
                                         f"{spec.max_depth}", locate(("agents", name, "max_depth"))))
        problems += _check_names(name, spec, known, locate)
        problems += [_problem("agents.unknown_directed", f"{name}: directs names '{other}', which is not defined",
                              locate(("agents", name, "directs", i)), f"define agents.{other}, or remove it there")
                     for i, other in enumerate(spec.directs) if other != OWN and other not in agents]
        problems += [_problem("agents.unknown_handed", f"{name}: hands_on_to names '{other}', which people can't ask",
                              locate(("agents", name, "hands_on_to", i)), "name another agent of `entry:`")
                     for i, other in enumerate(spec.hands_on_to)
                     if other == name or other not in agents or (entry and other not in entry)]
    problems += _check_assistant([name for name, spec in agents.items() if spec.role == "assistant"], entry, locate)
    for cycle in _cycles(agents):
        problems.append(_problem("agents.cycle", f"members form a cycle: {' -> '.join(cycle)}",
                                 locate(("agents", cycle[0], "members")), "remove one member from the cycle"))
    tool_names = [s.as_tool.name for s in agents.values() if s.as_tool]
    for dup in sorted({n for n in tool_names if tool_names.count(n) > 1}):
        problems.append(_problem("agents.as_tool_name", f"two agents are exposed as tool '{dup}'", locate(("agents",))))
    return problems
