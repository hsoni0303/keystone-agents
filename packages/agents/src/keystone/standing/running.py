"""One run of a standing agent: a normal run of its agent, on its own chat, as its person, with nobody there."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from keystone.agents.unattended import Unattended
from keystone.core.errors import told
from keystone.core.principal import Principal, thread_key
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.standing import Outcome, StandingAgent, StandingRun
from keystone.core.state import FINAL, RESULTS
from keystone.standing.reading import day_at

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.standing.book import Standing


@dataclass
class Ended:
    """How a run ended, and what it read."""

    outcome: Outcome
    final: dict[str, Any] = field(default_factory=dict)
    """The checked answer's record."""
    ctx: RunContext | None = None
    """A context that holds what the run read."""
    error: str | None = None
    answered: bool = False
    """Its person answered what it asked."""
    seen: bool = False
    """They were there when it ended, so they need not be told."""


class Runner(Protocol):
    """Works on runs. The server has its own, which shows each run's events to whoever follows it."""

    async def work(self, run: StandingRun, agent: StandingAgent, person: Principal, *, again: bool) -> Ended | None:
        """Work on a run to its end; None when this server stops before, and another one goes on with it. `again`: a
        server that is gone had begun this very try."""
        ...


def alone(standing: Standing, run: StandingRun, agent: StandingAgent) -> Unattended:
    since = run.started_at if run.asked_at else None  # after an answer it is still the same run
    return Unattended(since=since or utcnow(), why=f"{run.cause.words} {run.cause.hint}".strip(), about=run.cause.about,
                      brought=run.cause.brought, outside=run.cause.outside,
                      unwanted=[n.note or n.text for n in agent.not_wanted],
                      drafts=agent.drafts, asks=agent.asks, repeated=agent.repeat,
                      not_repeated=agent.not_repeated or "", today=day_at(standing.keystone, standing.now()))


class RunsHere:
    """Runs in this process, without a server."""

    def __init__(self, standing: Standing) -> None:
        self.standing = standing

    async def work(self, run: StandingRun, agent: StandingAgent, person: Principal, *, again: bool) -> Ended | None:
        keystone = self.standing.keystone
        ctx = alone(self.standing, run, agent).apply(
            keystone.context(person, thread_id=thread_key(person, agent.chat)))
        ctx.run_id = run.run_id
        try:
            reply = await keystone.ask(agent.goal, agent=agent.entry, context=ctx,
                                       depth=agent.depth if agent.depth in keystone.builder.depths else None)
        except Exception as exc:
            return Ended("failed", error=told(exc)[1])
        return Ended("waiting" if reply.is_waiting else "finished", reply.final or {}, ctx)


async def held_in(keystone: Keystone, entry: str, person: Principal, thread: str, *, run: Unattended | None = None
                  ) -> tuple[RunContext, dict[str, Any]]:
    """A context with what a stored chat of the person holds, and the record of its last answer. `run`: with what that
    run read alone, on its day."""
    await keystone.prepare()
    ctx = keystone.context(person, thread_id=thread)
    if run is not None:
        run.apply(ctx)
    state = (await keystone.compile(entry).aget_state({"configurable": {"thread_id": thread}})).values or {}
    await keystone.runs.carry_on(ctx)
    ctx.store.load(state.get(RESULTS) or {})
    return ctx, state.get(FINAL) or {}
