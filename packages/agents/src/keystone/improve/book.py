"""What was found to make agents better, kept until somebody decides. Finding it takes long and asks the model a lot, so
`keystone improve run` does it, at night if you like; here it is only read, kept and dropped."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from keystone.core.errors import KeystoneError, existing
from keystone.core.results import utcnow
from keystone.core.specdoc import spec_hash
from keystone.improve.trying import Improvement, keep
from keystone.observability import Observability
from keystone.storage import ImprovementsHere, ImprovementStore, LastingImprovements, Proposed
from keystone.storage.answers import Marks
from keystone.storage.shared import StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone

SIDE = timedelta(days=30)
"""How far back, and how far on, answers are counted around the day an agent got its lessons."""


class DecidedError(KeystoneError):
    code = "improvement.decided"


class Since(BaseModel):
    """How the agent's answers did in the days before it got its lessons, and since."""

    before: Marks
    after: Marks


class Improvements:
    def __init__(self, keystone: Keystone, *, store: ImprovementStore | None = None) -> None:
        self.keystone = keystone
        self.store: StoreInUse[ImprovementStore] = StoreInUse(keystone, store, ImprovementsHere, LastingImprovements)
        keystone.services["improvements"] = self

    async def propose(self, found: Improvement) -> Proposed:
        """Keep it for somebody to decide on. An earlier one for the agent that nobody decided on is replaced."""
        made = Proposed(id=uuid.uuid4().hex[:12], agent=found.agent, found=found.model_dump(mode="json"))
        await (await self.store()).add(made)
        return made

    async def newest(self) -> list[Proposed]:
        return await (await self.store()).newest()

    async def get(self, id: str) -> Proposed:
        return existing(await (await self.store()).get(id), f"improvement '{id}'")

    def fits(self, one: Proposed) -> bool:
        """Whether the agent is still the one that was measured."""
        spec = self.keystone.agents.get(one.agent)
        return spec is not None and spec_hash(spec) == found_in(one).base

    async def keep(self, id: str, *, by: str | None = None) -> Proposed:
        """Give the agent its lessons, as a new version of it."""
        one = await self._open(id)
        saved = await keep(self.keystone, found_in(one), by=by)
        # the agent has them now, so this holds even if somebody dropped it in the same moment
        await (await self.store()).decide(id, "kept", among=["open", "dropped", "replaced"], by=by,
                                          version=saved.version)
        return await self.get(id)

    async def drop(self, id: str, *, by: str | None = None) -> Proposed:
        if not await (await self.store()).decide((await self._open(id)).id, "dropped", among=["open"], by=by):
            await self._open(id)
        return await self.get(id)

    async def since(self, one: Proposed, now: datetime | None = None) -> Since | None:
        """None when it wasn't kept, or nobody keeps what people and judges say of answers."""
        seen = self.keystone.services.get("observability")
        if one.state != "kept" or one.decided_at is None or not isinstance(seen, Observability) or not seen.answers:
            return None
        store, then = await seen.answers.store(), one.decided_at
        return Since(before=await store.marks(one.agent, then - SIDE, then),
                     after=await store.marks(one.agent, then, min(now or utcnow(), then + SIDE)))

    async def _open(self, id: str) -> Proposed:
        one = await self.get(id)
        if one.state != "open":
            raise DecidedError(f"this was {one.state} already" + (f" by {one.decided_by}" if one.decided_by else ""))
        return one


def found_in(one: Proposed) -> Improvement:
    return Improvement.model_validate(one.found)


def shown(one: Proposed) -> dict[str, Any]:
    """One in a list: what would change and why it is thought better."""
    found = found_in(one)
    return one.model_dump(mode="json", exclude={"found"}) | {
        "before": found.before, "lessons": found.lessons, "why": found.decision.why if found.decision else [],
        "measured": {k: m.model_dump() for k, m in found.decision.measured.items()} if found.decision else {}}
