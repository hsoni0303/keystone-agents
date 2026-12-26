"""A person's standing rules for actions: let it be done, ask me, or never. Which one counts for a call, and when an
"allow" doesn't."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from keystone.core.errors import KeystoneError
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.sources import outside_sources
from keystone.core.state import ASKED_BY_AGENT, TOLD_BY_AGENT

May = Literal["allow", "ask", "never"]
STRICT: Final[dict[May, int]] = {"allow": 0, "ask": 1, "never": 2}


class RuleError(KeystoneError):
    code = "rule.refused"


class Rule(BaseModel):
    """What may be done with one tool, for calls whose arguments are as `where` says."""

    model_config = ConfigDict(frozen=True)

    id: str
    owner: str
    tool: str
    may: May
    where: dict[str, str | int | float | bool] = Field(default_factory=dict)
    """Arguments that must be exactly so; empty: every call of the tool."""
    chat: str | None = None
    """It counts only in this chat (its stored thread): code found it in what the person said there."""
    offers: May | None = None
    """What it becomes everywhere once the person says so (`ApprovalRules.keep`)."""
    said: str = ""
    """Their sentence."""
    created_at: datetime = Field(default_factory=utcnow)

    def fits(self, tool: str, args: Mapping[str, Any]) -> bool:
        return tool == self.tool and all(name in args and _same(args[name], value)
                                         for name, value in self.where.items())


def _same(given: Any, value: str | int | float | bool) -> bool:
    if isinstance(given, bool) is not isinstance(value, bool):
        return False
    return bool(given == value)


def ruled(rules: Sequence[Rule], tool: str, args: Mapping[str, Any]) -> Rule | None:
    """The rule that counts for a call: the one that says most about its arguments, and of two the stricter. What the
    person said in the chat can only make it stricter."""
    fit = [r for r in rules if r.fits(tool, args)]
    counts = max((r for r in fit if r.chat is None), key=lambda r: (len(r.where), STRICT[r.may]), default=None)
    return max((r for r in (counts, *(r for r in fit if r.chat is not None)) if r is not None),
               key=lambda r: STRICT[r.may], default=None)


def only_theirs(ctx: RunContext) -> bool:
    """Whether nobody but the person can have asked for an action: they put the question themselves, no agent
    said anything to it since, and the run holds nothing that people outside wrote."""
    return not (ctx.service(ASKED_BY_AGENT) or ctx.service(TOLD_BY_AGENT) or outside_sources(ctx))
