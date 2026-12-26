"""What is wrong with a project's `standing:`, found before anybody sets a standing agent up."""

from __future__ import annotations

import inspect
from typing import TYPE_CHECKING

from keystone.core.check import team, using
from keystone.core.errors import KeystoneError, Problem, setting_problem
from keystone.core.plugins import import_object
from keystone.core.project import settings_of
from keystone.standing.book import entries_of, free_members
from keystone.standing.config import StandingConfig
from keystone.standing.triggers import OURS, Trigger
from keystone.tools import PROPOSE_STANDING

if TYPE_CHECKING:
    from keystone.agents import Keystone


def standing_problems(keystone: Keystone, config: StandingConfig | None = None) -> list[Problem]:
    """`config`: the project's `standing:` section unless given."""
    if not keystone.features.standing:
        return []
    config, _ = settings_of(StandingConfig, "standing", keystone.project, config)
    unknown = [n for n in config.agents or [] if n not in keystone.agents]
    found = [setting_problem("standing.agents",
                             f"'{n}' is no agent here", f"name one of: {', '.join(sorted(keystone.agents))}")
             for n in unknown]
    for name in config.agents or []:
        if name not in unknown and (free := free_members(name, keystone.agents)):
            found.append(setting_problem("standing.agents",
                                         f"'{name}' works by itself, and nothing keeps {', '.join(free)} "
                                         "in its team from acting: keystone doesn't make their graphs",
                                         "be sure they only read, or leave the agent out", severity="warning"))
    for kind, path in config.triggers.items():
        found += _trigger_problems(kind, path)
    for name, feed in config.feeds.items():
        found += _import_problems(f"feeds.{name}", feed.impl)
    for name, need in config.needs.items():
        found += _import_problems(f"needs.{name}", need.impl)
    if config.notify is not None:
        found += _import_problems("notify", config.notify.impl)
    return found + _tool_problems(keystone, config)


def _import_problems(where: str, path: str) -> list[Problem]:
    try:
        import_object(path)
    except KeystoneError as exc:
        return [setting_problem(f"standing.{where}", exc.message, exc.fix or "check the import path")]
    return []


def _trigger_problems(kind: str, path: str) -> list[Problem]:
    if missing := _import_problems("triggers", path):
        return missing
    made = import_object(path)
    if not (inspect.isclass(made) and issubclass(made, Trigger)):
        return [setting_problem("standing.triggers",
                                f"{path} is no Trigger", "make it a subclass of keystone.standing.Trigger")]
    if getattr(made, "kind", None) != kind:
        return [setting_problem("standing.triggers",
                                f"{path} is called '{kind}' here and '{getattr(made, 'kind', '')}' in its class",
                                "give both the same name")]
    return [setting_problem("standing.triggers",
                            f"'{kind}' takes the place of keystone's own", "leave it if that is meant",
                            severity="warning")] if kind in OURS else []


def _tool_problems(keystone: Keystone, config: StandingConfig) -> list[Problem]:
    """An agent that proposes what could never run."""
    if not (names := using(PROPOSE_STANDING, keystone.agents)):
        return []
    try:
        entries = entries_of(keystone, config)
    except KeystoneError:  # no single entry agent: said elsewhere
        return []
    if any(PROPOSE_STANDING in s.tool_names() for n in entries for s in team(n, keystone.agents)):
        return []
    return [setting_problem("standing.agents",
                            f"{names} can propose standing agents, and none of its teams may work by itself",
                            "name the entry agent in standing.agents")]
