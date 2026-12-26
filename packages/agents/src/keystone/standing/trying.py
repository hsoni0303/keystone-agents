"""A try run: what a standing agent would do, before it does it. What it reads is real; what would change something is
noted and not done, and the report of it is written by code from that note, not by the model."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from keystone.agents.unattended import TRIED, Unattended
from keystone.core.errors import told
from keystone.core.hashing import new_id
from keystone.core.principal import thread_key
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.standing import StandingAgent, StandingStateError
from keystone.core.words import phrase
from keystone.standing.reading import day_at

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.core.display import Display
    from keystone.core.principal import Principal
    from keystone.standing.book import Standing

WHY = "Its person tries out what it does."
NOTHING = phrase("It would have changed or sent nothing.")
WOULD = phrase("It would have done {n} things. None of them was done:")
ONE = phrase("It would have done one thing. It was not done:")
ASKS = phrase("{what}, after asking you")
MORE = phrase("and more: only the first {n} are noted")


TRYING = "trying_out"
"""The service with the people who are trying something out on this server: one thing at a time each, beside the runs
they may have (`server.limits.runs_at_once`)."""
INSTEAD_OF = "instead_of_chat"
"""The service with the chat (its stored thread) that a try run works as if it were in."""


class Would(BaseModel):
    """A call that was noted and not made."""

    tool: str
    args: dict[str, Any]
    asks: bool = False
    """It would have asked the person first."""


class Tried(BaseModel):
    would: list[Would] = Field(default_factory=list)
    more: bool = False
    """There were more calls than are noted."""
    report: str
    """The same in words, for a person."""
    text: str = ""
    """Its answer."""
    error: str | None = None


def reported(would: list[Would], more: bool, display: Display) -> str:
    if not would:
        return display.say(NOTHING)
    lines = [display.say(ONE) if len(would) == 1 else display.say(WOULD, n=len(would))]
    for one in would:
        what = f"{one.tool} {json.dumps(one.args, ensure_ascii=False, default=str)}"
        lines.append(f"- {display.say(ASKS, what=what) if one.asks else what}")
    return "\n".join([*lines, *([f"- {display.say(MORE, n=len(would))}"] if more else [])])


async def nothing_kept(ctx: RunContext) -> None:
    """A try run reads what is remembered, as the real one would, and leaves nothing to be remembered."""
    ctx.incognito = ctx.incognito or ctx.service(TRIED) is not None


async def tried(standing: Standing, person: Principal, agent: StandingAgent) -> Tried:
    """Its work once."""
    run = Unattended(since=utcnow(), why=WHY, unwanted=[n.note or n.text for n in agent.not_wanted],
                     drafts=agent.drafts, asks=agent.asks, tries=True,
                     today=day_at(standing.keystone, standing.now()))
    return await tried_once(standing.keystone, person, agent.goal, agent.entry, run,
                            {INSTEAD_OF: thread_key(person, agent.chat)})


async def tried_once(keystone: Keystone, person: Principal, question: str, entry: str, run: Unattended,
                     services: dict[str, Any]) -> Tried:
    """A question worked on in a chat that is gone afterwards and of which nothing is remembered."""
    thread, trying = thread_key(person, f"try-{new_id()}"), keystone.services.setdefault(TRYING, set())
    if person.hashed_id() in trying:
        raise StandingStateError("you are trying something out already", fix="wait until it has answered")
    ctx = run.apply(keystone.context(person, thread_id=thread))
    ctx.services |= services
    text, error = "", None
    trying.add(person.hashed_id())
    try:
        text = (await keystone.ask(question, agent=entry, context=ctx)).text
    except Exception as exc:
        error = told(exc)[1]
    finally:
        trying.discard(person.hashed_id())
        await keystone.forget(thread)
    noted = ctx.services[TRIED]
    would = [Would.model_validate(one) for one in noted.calls]
    return Tried(would=would, more=noted.more, report=reported(would, noted.more, keystone.display), text=text,
                 error=error)
