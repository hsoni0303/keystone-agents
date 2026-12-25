"""Changing agents while the app runs: a new version, an earlier one brought back, an agent taken away. The next
question uses it, on every server that shares the database; running and waiting ones finish with the versions they
began with."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path

from keystone.agents.build import Builder
from keystone.context import read_prompt
from keystone.core.check import is_prompt_file
from keystone.core.errors import Location, Problem, described
from keystone.core.specdoc import Change, changes
from keystone.core.specs import AgentSpec
from keystone.core.specstore import SpecRegistry, SpecVersion
from keystone.mcp.client import McpClient


def with_prompts(spec: AgentSpec, root: Path) -> AgentSpec:
    """The spec with the text of its prompt files in place of their names: a version is whole in itself. A file that
    isn't there stays named, for the check to report."""
    texts = {}
    for name in ("prompt", "base_prompt"):
        if is_prompt_file(getattr(spec, name)):
            try:
                text = read_prompt(getattr(spec, name), root) or ""
            except (OSError, UnicodeDecodeError):
                continue
            texts[name] = f"{text}\n" if is_prompt_file(text) else text
    return spec.model_copy(update=texts) if texts else spec


class Editing:
    """The part of `Keystone` that changes its agents."""

    agents: dict[str, AgentSpec]
    builder: Builder
    registry: SpecRegistry
    mcp: McpClient

    async def open(self) -> None:
        raise NotImplementedError

    async def refresh(self) -> None:
        """Take over what was edited since, here or on another server (each question does)."""
        await self.open()
        await self.registry.refresh()
        if self.agents is not self.registry.agents:
            self.agents = self.registry.agents
            self.builder = self.builder.edition(self.agents)

    def set_aside(self) -> list[Problem]:
        """The edits that are not in use because they don't fit the project any more."""
        return [p.model_copy(update={"severity": "warning", "message": f"its edited version is not used: {p.message}"})
                for problems in self.registry.aside.values() for p in problems]

    async def _unbuildable(self, spec: AgentSpec, agents: Mapping[str, AgentSpec]) -> list[Problem]:
        """Why the agent can't be made: what only shows when it is, before a person's question finds it."""
        try:
            await self.mcp.prepare([spec.mcp] if spec.mcp else [], strict=True)
            await asyncio.to_thread(self.builder.edition(dict(agents)).compiled, spec)
        except Exception as exc:
            return [Problem(code="agents.unbuildable", message=f"{spec.name} can't be made: {described(exc)}",
                            location=Location(path=f"agents.{spec.name}"))]
        return []

    async def problems_with(self, spec: AgentSpec) -> list[Problem]:
        """What would keep this version of an agent from being saved. Nothing is changed."""
        await self.refresh()
        return await self.registry.problems_with(with_prompts(spec, self.builder.root))

    async def update(self, spec: AgentSpec, *, by: str | None = None, note: str | None = None,
                     based_on: int | None = None) -> SpecVersion:
        """Check and swap in a new version of an agent; the next question uses it, running ones finish on the old.
        `based_on`: the number of the version it was made from; refused if somebody saved another since."""
        await self.open()
        saved = await self.registry.save(with_prompts(spec, self.builder.root), by=by, note=note, based_on=based_on)
        await self.refresh()
        return saved

    async def roll_back(self, name: str, version: int, *, by: str | None = None, note: str | None = None,
                        based_on: int | None = None) -> SpecVersion:
        """Bring an earlier version of an agent back, as a new one. Version 0 is that of the project's files."""
        await self.open()
        saved = await self.registry.roll_back(name, version, by=by, note=note, based_on=based_on)
        await self.refresh()
        return saved

    async def remove(self, name: str, *, by: str | None = None, note: str | None = None,
                     based_on: int | None = None) -> SpecVersion:
        """Take an agent away that is not in the project's files; one that is loses its edits."""
        await self.open()
        saved = await self.registry.remove(name, by=by, note=note, based_on=based_on)
        await self.refresh()
        return saved

    async def versions(self, name: str) -> list[SpecVersion]:
        """Every version of an agent: who made it, when and why. The files' own is version 0."""
        await self.open()
        return await self.registry.versions(name)

    async def compare(self, name: str, before: int, after: int) -> list[Change]:
        """The fields two versions of an agent differ in."""
        await self.open()
        old, new = [await self.registry.readable(name, n) for n in (before, after)]
        return changes(old, new)
