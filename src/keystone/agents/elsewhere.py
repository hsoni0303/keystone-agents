"""Members that are agents elsewhere (`kind: remote`). What they do is `keystone.a2a`'s, one layer up and an extra:
it is imported by name, once a project has one."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from keystone.agents.members import MEMBER_KINDS, Team
from keystone.core.check import Locate, team
from keystone.core.errors import Problem, require_extra
from keystone.core.plugins import import_object
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec, RemoteSpec

if TYPE_CHECKING:
    from keystone.agents.keystone import Keystone


def remotes(agents: Mapping[str, AgentSpec]) -> list[RemoteSpec]:
    return [spec for spec in agents.values() if isinstance(spec, RemoteSpec)]


def works_with_others(ks: Keystone, name: str) -> bool:
    """Whether the project serves an agent to others, or someone in this one's team is one elsewhere."""
    return bool(ks.a2a and ks.a2a.serve) or any(
        isinstance(member, RemoteSpec) for member in team(name, ks.agents))


@MEMBER_KINDS.register("remote")
async def run_remote(spec: AgentSpec, ctx: RunContext, request: str, team: Team) -> dict[str, Any]:
    require_extra("a2a", "a2a")
    final: dict[str, Any] = await import_object("keystone.a2a.member:run_remote")(spec, ctx, request)
    return final


async def meet(agents: dict[str, AgentSpec]) -> bool:
    """Read the cards of agents elsewhere that nobody has met yet. True when one of them said what it is for."""
    if not (found := remotes(agents)):
        return False
    require_extra("a2a", "a2a")
    learned: bool = await import_object("keystone.a2a.member:meet")(found)
    return learned


def a2a_config(given: Any) -> Any:
    """`a2a:` as its settings (`keystone.a2a.A2AConfig`); None when a project says nothing about it."""
    return import_object("keystone.a2a.config:A2AConfig").model_validate(dict(given)) if isinstance(
        given, Mapping) else given


def remote_problems(ks: Keystone, agents: Mapping[str, AgentSpec], locate: Locate | None) -> list[Problem]:
    if ks.a2a is None and not remotes(agents):
        return []
    config = ks.a2a or a2a_config({})
    dev = bool(config and config.serve) and ks.project is not None and ks.project.section("server").auth == "dev"
    found: list[Problem] = import_object("keystone.a2a.checks:problems")(
        dict(agents), ks.entry, config, on=ks.features.a2a, dev_auth=dev, locate=locate)
    return found
