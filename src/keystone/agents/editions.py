"""Which versions of the agents a run works with. An edit makes a new builder (`Builder.edition`) for the questions that
follow; a run keeps the one it began with. What a run is kept with says how to make that builder again: the content
hash of each agent of its team and the agent itself, so it is found after a restart and on any server, whatever became
of the files and the saved versions since."""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from keystone.agents.build import Builder
from keystone.core.check import team
from keystone.core.errors import ConfigError, Problem
from keystone.core.run import RunContext
from keystone.core.settings import given
from keystone.core.specdoc import read_doc, spec_doc, spec_hash
from keystone.core.specs import AgentSpec

log = logging.getLogger("keystone.agents")
TEAM = "team"
"""The run's service that holds its builder."""
REPLACED = "agents_replaced"
"""The run's service that names agents whose versions could not be made again, until the person is told."""
Key = frozenset[tuple[str, str]]


def works_with(ctx: RunContext, builder: Builder, replaced: list[str] | None = None) -> None:
    """The run asks these agents from here on."""
    ctx.services |= {TEAM: builder, "tool_owners": builder.owners, REPLACED: replaced or []}


def _kept(spec: AgentSpec) -> dict[str, Any]:
    try:
        return {"hash": spec_hash(spec), "spec": spec_doc(spec)}
    except ConfigError:  # it holds Python objects: only a process with the same ones can go on with it
        return {"hash": spec_hash(spec), "spec": None}


def _key(kept: Mapping[str, Any]) -> Key:
    return frozenset((name, one["hash"]) for name, one in kept.items())


class Editions:
    def __init__(self, now: Callable[[], Builder], errors: Callable[[Mapping[str, AgentSpec]], list[Problem]], *,
                 most: int = 32) -> None:
        """`now` gives the builder of the agents as they stand, `errors` what is wrong with a set of agents; `most`
        earlier sets are kept built, for runs that began with them."""
        self.now = now
        self.errors = errors
        self.most = most
        self._made: OrderedDict[Key, tuple[Builder, list[str]]] = OrderedDict()

    def kept(self, ctx: RunContext, entry: str | None) -> dict[str, Any]:
        """The agents of a run that begins (`entry` and its team, or all), as they are written down with it."""
        builder: Builder = ctx.service(TEAM) or self.now()
        agents = team(entry, builder.agents) if entry else builder.agents.values()
        kept = {spec.name: _kept(spec) for spec in agents}
        self._remember(_key(kept), (builder, []))
        return kept

    def of(self, kept: Mapping[str, Any]) -> tuple[Builder, list[str]]:
        """The builder a run was kept with, and the agents it has in today's version because theirs can't be made
        again: they held Python objects that are gone, or don't fit the project as it is now."""
        now, key = self.now(), _key(kept)
        other = {n: one["spec"] for n, one in kept.items() if n not in now.agents
                 or spec_hash(now.agents[n]) != one["hash"]}
        if not other:
            return now, []
        if made := self._made.get(key):
            self._made.move_to_end(key)
            return made
        made = self._again(now, other)
        if not made[1]:
            self._remember(key, made)
        return made

    def _again(self, now: Builder, other: Mapping[str, Any]) -> tuple[Builder, list[str]]:
        found: dict[str, AgentSpec] = {}
        for name, document in other.items():
            try:
                found[name] = read_doc(name, document or {}, partial(given, root=now.root))
            except ValueError as exc:
                log.warning("a run goes on with today's version of agent '%s': its own can't be made again (%s)", name,
                            exc if document else "it held Python objects")
        if problems := self.errors({**now.agents, **found}):
            log.warning("a run goes on with today's versions of %s: %s", ", ".join(found),
                        "; ".join(p.message for p in problems))
            found = {}
        return now.edition({**now.agents, **found}), sorted(set(other) - set(found))

    def _remember(self, key: Key, made: tuple[Builder, list[str]]) -> None:
        self._made[key] = made
        self._made.move_to_end(key)
        while len(self._made) > self.most:
            self._made.popitem(last=False)

    def forget(self) -> None:
        self._made.clear()
