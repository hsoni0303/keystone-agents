"""The spec registry: a project's agents as they stand now, and every version of each.

The agents of the project's files are the base. A saved edit takes the place of the file's version until it is rolled
back to version 0, which is the file's. Nothing is overwritten: each change is a version of its own with who made it,
when and why, a roll-back and a removal too. A change counts from the moment the store has it, for every registry on
the same store (`refresh`), and it can only be added after the last one its author has seen.

An edit that no longer fits the project (its tool is gone from the code) is set aside: the file's version stands in,
or the agent is not there, and everything else goes on."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from keystone.core.check import flatten
from keystone.core.errors import ConfigError, KeystoneError, Location, NotFoundError, Problem
from keystone.core.results import utcnow
from keystone.core.specdoc import spec_hash
from keystone.core.specs import AgentSpec

log = logging.getLogger("keystone.agents")
Agents = Mapping[str, AgentSpec]
Check = Callable[[Agents], list[Problem]]
"""Every problem these agents have together."""
Trial = Callable[[AgentSpec, Agents], Awaitable[list[Problem]]]
"""What goes wrong when one agent is made, with these beside it."""
FILES = 0
"""The version of an agent that the project's files have."""


class SpecChangedError(KeystoneError):
    """Somebody else changed the agent after the version this change was made from."""

    code = "agent.changed"


class SpecRefusedError(ConfigError):
    """A version of an agent that would not work, or would break another; `problems` names every reason."""

    code = "agent.invalid"


class SpecVersion(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)

    name: str
    version: int
    spec: AgentSpec | None = None
    """None: from here on the file's version stands again, or, if there is none, the agent is gone."""
    unreadable: str | None = None
    """Why a version that is kept can't be read by this release."""
    base: str | None = None
    """The content hash of the file's version when this one was saved."""
    restores: int | None = None
    """The earlier version it brings back."""
    created_at: datetime | None = Field(default_factory=utcnow)
    created_by: str | None = None
    note: str | None = None
    revision: int = 0
    """Its place among the changes to all agents."""


@runtime_checkable
class SpecStore(Protocol):
    """Where versions are kept: in memory, in the project's database, or in a store of your own."""

    async def revision(self) -> int:
        """The number of the last change to any agent; 0 before the first. Asked before every question."""
        ...

    async def latest(self) -> list[SpecVersion]:
        """The last version of each agent that was ever changed."""
        ...

    async def versions(self, name: str) -> list[SpecVersion]:
        """Every version of one agent, the first one first."""
        ...

    async def add(self, version: SpecVersion, after: int) -> bool:
        """Keep it as the change that follows change `after`; False when another one did already."""
        ...


class InMemorySpecStore:
    def __init__(self) -> None:
        self._changes: list[SpecVersion] = []

    async def revision(self) -> int:
        return len(self._changes)

    async def latest(self) -> list[SpecVersion]:
        return list({v.name: v for v in self._changes}.values())

    async def versions(self, name: str) -> list[SpecVersion]:
        return [v for v in self._changes if v.name == name]

    async def add(self, version: SpecVersion, after: int) -> bool:
        if after != len(self._changes):
            return False
        self._changes.append(version.model_copy(update={"revision": after + 1}))
        return True


class SpecRegistry:
    def __init__(self, files: Agents | None = None, store: SpecStore | None = None, check: Check | None = None,
                 trial: Trial | None = None) -> None:
        self.files = dict(files or {})
        self.store: SpecStore = store or InMemorySpecStore()
        self.check = check
        self.trial = trial
        self.agents = dict(self.files)
        """The agents as they stand."""
        self.edits: dict[str, SpecVersion] = {}
        """The last change to each agent."""
        self.aside: dict[str, list[Problem]] = {}
        """Why an agent's edit is not in use."""
        self._seen = 0
        self._lock = asyncio.Lock()

    async def refresh(self) -> bool:
        """Take over what was changed, here or elsewhere. True when something was."""
        async with self._lock:
            revision = await self.store.revision()
            if revision == self._seen:
                return False
            latest = await self.store.latest()
            self._stand(latest)
            self._seen = max((v.revision for v in latest), default=0)
            return True

    def errors(self, agents: Agents) -> list[Problem]:
        """What is wrong with these agents that isn't wrong with the files' own."""
        if self.check is None:
            return []
        known = {p for p in self.check(self.files) if p.severity == "error"}
        return [p for p in self.check(agents) if p.severity == "error" and p not in known]

    async def problems_with(self, spec: AgentSpec) -> list[Problem]:
        """What would keep this version of an agent from being saved."""
        agents = _with(self.agents, spec)
        return self.errors(agents) or (await self.trial(spec, agents) if self.trial else [])

    def _stand(self, latest: list[SpecVersion]) -> None:
        self.edits = {v.name: v for v in latest}
        left = {v.name: v.spec for v in latest if v.spec is not None}
        agents = {**self.files, **flatten(left.values()), **left}
        if self.errors(agents):  # one by one, so that an edit is set aside only for what is wrong with itself
            agents = dict(self.files)
            while fits := next((n for n, spec in left.items() if not self.errors(_with(agents, spec))), None):
                agents = _with(agents, left.pop(fits))
        else:
            left = {}
        self.agents = agents
        self.aside = {name: self.errors(_with(agents, spec)) for name, spec in left.items()}
        self.aside |= {v.name: [_problem(v.name, v.unreadable)] for v in latest if v.unreadable}
        for name, problems in self.aside.items():
            log.warning("the edited version of agent '%s' is not used%s: %s", name,
                        "; its file's stands in" if name in self.files else "", "; ".join(p.message for p in problems))
        for name in filter(self.file_changed, agents):
            log.warning("agent '%s' was changed in the project's files after it was edited: the edited version %d is "
                        "used until it is rolled back to 0", name, self.edits[name].version)

    def current(self, name: str) -> SpecVersion:
        """The version in use."""
        edit = self.edits.get(name)
        if edit is not None and edit.spec is not None and name not in self.aside:
            return edit
        if name in self.files:
            return self._of_file(name)
        raise NotFoundError(f"no agent named '{name}'")

    def _of_file(self, name: str) -> SpecVersion:
        return SpecVersion(name=name, version=FILES, spec=self.files[name], created_at=None, created_by="files")

    def file_changed(self, name: str) -> bool:
        """Whether an edit is in use although the file's version was changed after it was saved."""
        edit = self.current(name)
        return edit.version != FILES and name in self.files and edit.base != spec_hash(self.files[name])

    async def versions(self, name: str) -> list[SpecVersion]:
        """Every version of the agent, the file's first."""
        found = [self._of_file(name)] if name in self.files else []
        found += await self.store.versions(name)
        if not found:
            raise NotFoundError(f"no agent named '{name}'")
        return found

    async def version(self, name: str, number: int) -> SpecVersion:
        for found in await self.versions(name):
            if found.version == number:
                return found
        raise NotFoundError(f"agent '{name}' has no version {number}")

    async def readable(self, name: str, number: int) -> AgentSpec:
        """What an agent was in one of its versions."""
        found = await self.version(name, number)
        if found.spec is None:
            raise NotFoundError(f"version {number} of agent '{name}' holds nothing to go back to: "
                                f"{found.unreadable or 'its edits were taken away there'}")
        return found.spec

    async def save(self, spec: AgentSpec, *, by: str | None = None, note: str | None = None,
                   based_on: int | None = None, restores: int | None = None) -> SpecVersion:
        """Check the agent together with the others, and keep it as its new version. One like the version in use
        changes nothing. `based_on`: the number of the last version its author saw."""
        return await self._change(spec.name, spec, by, note, based_on, restores)

    async def remove(self, name: str, *, by: str | None = None, note: str | None = None,
                     based_on: int | None = None) -> SpecVersion:
        """Take an agent's edits out of use: its file's version stands again, or, if it has none, it is gone."""
        return await self._change(name, None, by, note, based_on, FILES if name in self.files else None)

    async def roll_back(self, name: str, version: int, *, by: str | None = None, note: str | None = None,
                        based_on: int | None = None) -> SpecVersion:
        """Bring an earlier version back, as a new one. 0 is the file's, which then follows the file again."""
        target = await self.readable(name, version)
        if version == FILES:
            return await self.remove(name, by=by, note=note, based_on=based_on)
        return await self.save(target, by=by, note=note, based_on=based_on, restores=version)

    async def _change(self, name: str, spec: AgentSpec | None, by: str | None, note: str | None,
                      based_on: int | None, restores: int | None) -> SpecVersion:
        while True:
            await self.refresh()
            seen = self._seen  # what follows is judged by this state, so it is added to this one or not at all
            last = self.edits[name].version if name in self.edits else FILES
            based_on = last if based_on is None else based_on
            if based_on != last and (name in self.agents or based_on != FILES):
                raise SpecChangedError(f"agent '{name}' was changed meanwhile: it is at version {last}, and this "
                                       f"change was made from version {based_on}", fix="read it again, then change it")
            if spec is None:
                if last == FILES or (self.edits[name].spec is None and not self.edits[name].unreadable):
                    return self.current(name)
                problems = self.errors({n: s for n, s in {**self.agents, name: self.files.get(name)}.items() if s})
            else:
                if name not in self.aside and self.agents.get(name) == spec:
                    return self.current(name)
                problems = await self.problems_with(spec)
            if problems:
                done = "saved" if spec else "taken away"
                raise SpecRefusedError(f"agent '{name}' was not {done}: {len(problems)} problem(s)", problems=problems)
            version = SpecVersion(name=name, version=last + 1, spec=spec, created_by=by, note=note, restores=restores,
                                  base=spec_hash(self.files[name]) if name in self.files else None)
            if await self.store.add(version, seen):
                await self.refresh()
                return version


def _with(agents: Agents, spec: AgentSpec) -> dict[str, AgentSpec]:
    return {**agents, **flatten([spec])}


def _problem(name: str, message: str) -> Problem:
    return Problem(code="agents.unreadable", message=f"{name}: {message}", location=Location(path=f"agents.{name}"))
