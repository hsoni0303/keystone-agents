"""Reading as a standing agent's person, and the days as the project's calendar has them."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from keystone.agents.unattended import Unattended
from keystone.core.pack import calendar_of
from keystone.core.principal import Principal
from keystone.core.references import Resolved
from keystone.core.run import RunContext
from keystone.core.standing import StandingAgent, StandingError
from keystone.standing.recipes import Recipe, Tools, read_again, team_tools

if TYPE_CHECKING:
    from keystone.agents import Keystone


class SignedOutError(StandingError):
    """Its person must sign in before anything can be read as them."""

    code = "standing.signed_out"


def day_at(keystone: Keystone, now: datetime) -> date:
    return now.astimezone(ZoneInfo(calendar_of(keystone.pack).timezone)).date()


async def person_for(agent: StandingAgent, person: Callable[[dict[str, Any]], Awaitable[Principal | None]]
                     ) -> Principal:
    """The one it works for. Whoever a sign-in gives, it is never somebody else."""
    found = await person(agent.person)
    if found is None or found.hashed_id() != agent.owner:
        raise SignedOutError("you are signed out", fix="sign in, and it goes on by itself")
    return found


def read_as(keystone: Keystone, agent: StandingAgent, person: Callable[[dict[str, Any]], Awaitable[Principal | None]],
            now: Callable[[], datetime]) -> Callable[[Recipe], Awaitable[Resolved]]:
    """What reads a recipe again for a standing agent. Its person is asked for only when something is read."""

    async def read(recipe: Recipe) -> Resolved:
        await keystone.prepare()
        reader = await person_for(agent, person)
        return await read_now(keystone, reader, recipe, team_tools(keystone.builder, agent.entry), now())

    return read


def nobody_there(keystone: Keystone, person: Principal, now: datetime) -> RunContext:
    """What code reads with as this person, by itself."""
    ctx = keystone.context(person, thread_id=None)
    Unattended(since=now, today=day_at(keystone, now)).apply(ctx)
    return ctx


async def read_now(keystone: Keystone, person: Principal, recipe: Recipe, tools: Tools, now: datetime) -> Resolved:
    """Read a recipe as this person, with nobody there."""
    return await read_again(recipe, nobody_there(keystone, person, now), tools)
