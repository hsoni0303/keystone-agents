"""Standing rules (`ks.rules`): what a person lets agents do without asking, wants to be asked about, or never wants
done. Only people make them, and a person may loosen only what the app says they may."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from fnmatch import fnmatchcase
from typing import Any

from pydantic import Field

from keystone.core.errors import NotFoundError
from keystone.core.hashing import new_id
from keystone.core.principal import Principal
from keystone.core.ruling import May, Rule, RuleError
from keystone.core.run import RunContext
from keystone.core.settings import as_settings
from keystone.core.strict import Strict
from keystone.storage import RulesHere, RuleStore

THEIR_RULES = "their_rules"
"""The service that holds the person's rules, as they stood when the run began or went on."""


class ApprovalsConfig(Strict):

    may_allow: list[str] = Field(default_factory=list, description=(
        "the tools a person may let agents use without asking each time (`send_note`, `calendar_*`). Asking about a "
        "tool, or ruling it out, is always theirs to choose"))
    most: int = Field(default=100, ge=1, description="rules a person may have")


class ApprovalRules:
    def __init__(self, config: ApprovalsConfig | Mapping[str, Any] | None, ready: Callable[[], Awaitable[None]]
                 ) -> None:
        """`config`: the project's `approvals:`; without one there are no rules."""
        self.on = config is not None
        self.config = as_settings(ApprovalsConfig, config)
        self.store: RuleStore = RulesHere()
        self._ready = ready

    def __bool__(self) -> bool:
        return self.on

    def may_allow(self, tool: str) -> bool:
        return any(fnmatchcase(tool, pattern) for pattern in self.config.may_allow)

    async def note(self, ctx: RunContext) -> None:
        """A run begins or goes on: it reads the rules of its person."""
        if self.on:
            await self._ready()
            found = await self.store.of(ctx.principal.hashed_id())
            # what the app no longer lets people allow doesn't count, whenever it was allowed
            ctx.services[THEIR_RULES] = [r for r in found if r.may != "allow" or self.may_allow(r.tool)]

    async def all(self, person: Principal) -> list[Rule]:
        await self._ready()
        return await self.store.of(person.hashed_id())

    async def make(self, person: Principal, tool: str, may: May, where: Mapping[str, Any] | None = None) -> Rule:
        """A rule for calls of a tool, or for those with these arguments; it takes the place of the one before."""
        if may == "allow" and not self.may_allow(tool):
            raise RuleError(f"nobody can allow '{tool}' here", fix="have it asked about, or never done")
        await self._ready()
        rule = Rule(id=new_id(), owner=person.hashed_id(), tool=tool, may=may, where=dict(where or {}))
        if not await self.store.put(rule, most=self.config.most):
            raise RuleError(f"there are {self.config.most} rules already", fix="delete one first")
        return rule

    async def delete(self, person: Principal, id: str) -> None:
        await self._ready()
        if not await self.store.delete(person.hashed_id(), id):
            raise NotFoundError(f"no rule '{id}'")
