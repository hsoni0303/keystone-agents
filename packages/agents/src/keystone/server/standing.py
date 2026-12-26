"""Standing agents over HTTP, for their person: `GET/POST /standing`, `GET/PATCH/DELETE /standing/{id}`,
`POST /standing/{id}/confirm`, `pause`, `resume`, `run`, `GET /standing/{id}/runs`, and what they told:
`GET /standing/news`, `POST /standing/news/seen` and, as it comes, `GET /standing/news/stream`. Their runs are runs of
the server like any other: in the list of chats, to be followed and stopped there, and taken over by another server."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from ag_ui.core import BaseEvent, RunAgentInput
from fastapi import Depends, FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from keystone.agents.unattended import Unattended, asked_alone
from keystone.channels import Channels
from keystone.core.background import Background
from keystone.core.display import Display
from keystone.core.events import Event
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.core.standing import News, StandingAgent, StandingError, StandingRun, StandingStateError
from keystone.server.capabilities import STANDING, features_on, requires
from keystone.server.chat_state import resume_answers
from keystone.server.config import served_agents
from keystone.server.errors import Refused, body_within, refuse_with
from keystone.server.notices import LOOKS_AGAIN_S
from keystone.server.paging import Paged
from keystone.server.run import Run, RunBusyError
from keystone.server.starting import Starts, own_question, run_input
from keystone.server.told import Seen, told_stream
from keystone.standing import Clock, Draft, Edited, Ended, Rules, Standing
from keystone.standing.book import CHAT_OF, DEFAULT_RULES
from keystone.standing.hooks import LONGEST
from keystone.standing.recipes import Recipe, recipe_of, team_tools
from keystone.standing.repeating import Script
from keystone.standing.running import alone, held_in
from keystone.standing.trying import Tried
from keystone.storage import Chat, RunRecord

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.server.config import ServerConfig
    from keystone.server.reaching import Reach

Person = Annotated[Principal, Depends(requires(STANDING))]


class New(Draft):
    model_config = ConfigDict(extra="ignore")

    channel: str | None = None
    """The channel its chat stands in."""


class Fewer(BaseModel):
    note: str = ""
    """What is too much, in the person's words; empty: the like of that news."""


class Changed(Edited):
    """`trigger`: of the same kind, only what changes; null takes a setting away."""

    model_config = ConfigDict(extra="ignore")

    channel: str | None = None
    """Null takes its chat out of its channel."""


def _clock(keystone: Keystone, config: ServerConfig, starts: Starts, reach: Reach) -> Clock:
    """The clock of this server. A `Standing` made for the Keystone before is used as it is."""
    standing: Standing = keystone.service("standing", Standing)
    if standing.rules is DEFAULT_RULES:
        def may(person: Principal, entry: str) -> bool:
            return entry in served_agents(keystone, config) and STANDING in features_on(keystone, config, person)

        standing.rules = Rules(person=starts.person, may=may)
    served = ServedRuns(standing, starts, reach)
    clock = Clock(standing, served)
    beside = Background()

    async def look(run: Run) -> None:
        await asyncio.sleep(LOOKS_AGAIN_S)
        await served.ended(run, clock)

    async def ended(run: Run) -> None:
        if public_thread(run.key[0]).startswith(CHAT_OF):
            beside.start(look(run))

    starts.runs.on_done.append(ended)
    starts.answers = served.answers
    return clock


class ServedRuns:
    """Works on the runs of standing agents as runs of this server."""

    def __init__(self, standing: Standing, starts: Starts, reach: Reach) -> None:
        self.standing = standing
        self.starts = starts
        self.reach = reach
        self.runs = starts.runs

    async def work(self, run: StandingRun, agent: StandingAgent, person: Principal, *, again: bool) -> Ended | None:
        if self.runs.stopping:
            return None
        key = (thread_key(person, agent.chat), run.run_id)
        found, held_back = await self.runs.get(key) if again else None, alone(self.standing, run, agent)
        if isinstance(found, RunRecord):
            held_back = asked_alone(found.request.get("forwardedProps")) or held_back
        try:
            going = found or await self._start(run, agent, person, held_back)
            last: BaseEvent | None = None
            async for item in self.runs.follow(going, watching=False):
                last = item[1] if item is not None else last
        except asyncio.CancelledError:
            if not self.runs.stopping:  # it took too long
                await self.reach.cancel(key)
            raise
        now = await self.runs.get(key)
        if now is None or now.outcome is None:
            return None  # another server goes on with it
        if now.outcome == "failed":
            return Ended("failed", error=str(getattr(last, "message", "")) or "it broke off")
        outcome: Any = now.outcome
        ctx, final = await held_in(self.standing.keystone, agent.entry, person, key[0], run=held_back)
        return Ended(outcome, final, ctx)

    async def answers(self, person: Principal, asked: RunAgentInput) -> RunAgentInput:
        """The person's answer to what a standing agent asked in its chat: the run goes on as the one it was."""
        found = await self._asks_in(thread_key(person, asked.thread_id)) if resume_answers(asked) else None
        if found is None:
            return asked
        props = asked.forwarded_props if isinstance(asked.forwarded_props, dict) else {}
        return asked.model_copy(update={"forwarded_props": {**props, **alone(self.standing, found[1], found[0]
                                                                              ).as_props()}})

    async def _asks_in(self, thread: str) -> tuple[StandingAgent, StandingRun] | None:
        """The standing agent whose chat this is, and its run that waits for an answer there."""
        agent = await self.standing.of_chat(thread)
        runs = await (await self.standing.store()).runs(agent.id, limit=1) if agent is not None else []
        return (agent, runs[0]) if agent and runs and runs[0].asked_at and runs[0].ended_at is None else None

    async def ended(self, done: Run, clock: Clock) -> None:
        """A run ended in the chat of a standing agent that waits there: the person answered it, or asked something
        else instead."""
        if (found := await self._asks_in(done.key[0])) is None:
            return
        agent, run = found
        held_back = asked_alone(done.request.get("forwardedProps"))
        if held_back is None:
            await clock.answered(agent, run, Ended("cancelled"))
        elif done.outcome == "waiting":
            await clock.answered(agent, run, None)
        elif done.outcome == "finished":
            person = Principal.model_validate(done.person["person"])
            ctx, final = await held_in(self.standing.keystone, agent.entry, person, done.key[0], run=held_back)
            await clock.answered(agent, run, Ended("finished", final, ctx, answered=True, seen=done.watched))
        else:
            await clock.answered(agent, run, Ended("cancelled" if done.outcome == "cancelled" else "failed",
                                                   error=str(getattr(done.events[-1], "message", ""))))

    async def _start(self, run: StandingRun, agent: StandingAgent, person: Principal, held_back: Unattended) -> Any:
        """Begin it, once whatever its person asks in the same chat has ended."""
        await self._chat(agent, person)
        asked = run_input(agent.chat, run.run_id, own_question(run.run_id, agent.goal),
                          props=held_back.as_props() | ({"depth": agent.depth} if agent.depth else {}))
        while True:
            try:
                return await self.starts.asked(agent.entry, person, asked, limited=False)
            except RunBusyError:
                going = await self.runs.running(thread_key(person, agent.chat))
                if going is not None:
                    async for _ in self.runs.follow(going, watching=False):
                        pass

    async def _chat(self, agent: StandingAgent, person: Principal) -> None:
        """Its chat is called as the standing agent is."""
        store, thread = self.starts.chats.store, thread_key(person, agent.chat)
        opened = await store.open(Chat(thread=thread, owner=person.hashed_id(), id=agent.chat, agent=agent.entry,
                                       title=agent.name), None)
        if opened is not None and not opened.named:
            await store.change(thread, title=agent.name)


async def _where(standing: Standing, person: Principal, chats: Iterable[str | None]) -> dict[str | None, str | None]:
    """The channel each of these chats stands in."""
    channels: Channels = standing.keystone.services["channels"]
    store, ids = await channels.store(), [id for id in dict.fromkeys(chats) if id]
    found = await asyncio.gather(*(store.placed(thread_key(person, id)) for id in ids))
    return {id: placed.channel if placed else None for id, placed in zip(ids, found, strict=True)}


async def _place(standing: Standing, person: Principal, body: New | Changed, agent: StandingAgent | None = None
                 ) -> None:
    """Put its chat where the request says, or see before it is made that this can be done."""
    if "channel" not in body.model_fields_set:
        return
    channels: Channels = standing.keystone.services["channels"]
    if agent is not None:
        await channels.put(person, thread_key(person, agent.chat), body.channel)
    elif body.channel is not None:
        await channels.get(person, body.channel)


async def _shown(standing: Standing, person: Principal, agent: StandingAgent) -> dict[str, Any]:
    return _about(standing, agent, (await _where(standing, person, [agent.chat]))[agent.chat])


def _about(standing: Standing, agent: StandingAgent, channel: str | None) -> dict[str, Any]:
    try:
        trigger = standing.trigger(agent)
        words, watched = standing.words(agent), {r.what: r.steps[-1].tool for r in trigger.recipes()}
    except StandingError:
        words, watched = None, {}
    settings = {k: v for k, v in agent.trigger.items() if not (isinstance(v, dict) and "steps" in v)}
    can = {"proposed": ["confirm", "edit", "delete"], "on": ["edit", "pause", "run", "delete"],
           "paused": ["edit", "resume", "run", "delete"], "done": ["edit", "run", "delete"]}[agent.state]
    can += ["try"] if standing.config.try_run else []
    return agent.model_dump(mode="json", include={
        "id", "name", "goal", "entry", "tell", "drafts", "asks", "keep", "needs", "if_missing", "not_wanted", "depth",
        "by_code", "state", "paused", "warnings",
        "trouble", "next_at", "last_run_at", "created_at", "updated_at"}) | {
        "trigger": settings, "runs": words, "watches": watched, "thread_id": agent.chat, "channel": channel,
        "repeats": _repeats(agent), "can": can}


def _repeats(agent: StandingAgent) -> dict[str, Any]:
    """Whether code gives its answers, and what they always say: the words stay, only the figures are new."""
    script = Script.model_validate(agent.script) if agent.repeat and agent.script is not None else None
    return {"on": agent.repeat, "ready": script is not None, "says": script.words() if script else [],
            "reads": list(dict.fromkeys(s.tool for s in script.steps)) if script else [],
            "dates": script.dates if script else [], "why_not": agent.not_repeated if agent.repeat else None}


def _run_shown(run: StandingRun, display: Display) -> dict[str, Any]:
    return run.model_dump(mode="json", exclude={"owner", "agent", "chat"}) | {
        "run_id": run.run_id, "thread_id": run.chat, "moved": _moved(run, display)}


async def _news_shown(standing: Standing, person: Principal, news: list[News]) -> list[dict[str, Any]]:
    where = await _where(standing, person, (n.chat for n in news))
    return [n.model_dump(mode="json", exclude={"owner", "chat"}) | {
        "thread_id": n.chat, "channel": where.get(n.chat), "moved": _moved(n, standing.keystone.display)} for n in news]


def _moved(told: StandingRun | News, display: Display) -> list[dict[str, Any]]:
    return [m.model_dump(mode="json") | {"words": m.words(display)} for m in told.moved]


async def settings_from(standing: Standing, person: Principal, entry: str, given: dict[str, Any]) -> dict[str, Any]:
    """A trigger as it was sent, with what it watches read from the chat that holds it. How to read something is never
    taken from a request."""
    settings = dict(given)
    for name, value in given.items():
        if isinstance(value, dict) and set(value) == {"thread_id", "ref"}:
            ctx, _ = await held_in(standing.keystone, entry, person, thread_key(person, str(value["thread_id"])))
            settings[name] = recipe_of(str(value["ref"]), ctx, team_tools(standing.keystone.builder, entry)
                                       ).model_dump(mode="json")
        elif isinstance(value, dict) and set(value) & set(Recipe.model_fields):
            raise StandingError(f"{name}: say what to watch as {{thread_id, ref}}: a figure or list held in a chat")
    return settings


def standing_routes(app: FastAPI, keystone: Keystone, config: ServerConfig, starts: Starts, reach: Reach) -> Clock:
    """The routes, and the clock that this server is to look at."""
    clock = _clock(keystone, config, starts, reach)
    standing = clock.standing
    refuse_with(app, 422, StandingError)
    refuse_with(app, 409, StandingStateError)
    _news_routes(app, standing)
    _step_routes(app, standing)
    _hook_routes(app, standing)

    @app.get("/standing")
    async def listed(person: Person, page: Paged) -> dict[str, Any]:
        found, more = await page.of(partial(standing.page, person), lambda a: (a.created_at, a.id))
        where = await _where(standing, person, (a.chat for a in found))
        return {"standing": [_about(standing, a, where[a.chat]) for a in found], "next": more}

    @app.post("/standing", status_code=201)
    async def create(body: New, person: Person) -> dict[str, Any]:
        entry = body.entry or next(iter(standing.entries()), "")
        trigger = await settings_from(standing, person, entry, body.trigger)
        await _place(standing, person, body)
        made = await standing.create(person, body.model_dump(exclude={"channel"}) | {
            "entry": entry, "trigger": trigger})
        await _place(standing, person, body, made)
        return await _shown(standing, person, made)

    @app.get("/standing/{id}")
    async def one(id: str, person: Person) -> dict[str, Any]:
        return await _shown(standing, person, await standing.get(person, id))

    @app.patch("/standing/{id}")
    async def edit(id: str, body: Changed, person: Person) -> dict[str, Any]:
        changes = body.model_dump(exclude_none=True, exclude={"channel"})
        await _place(standing, person, body, await standing.get(person, id))
        if body.trigger is not None:
            agent = await standing.get(person, id)
            new = await settings_from(standing, person, agent.entry, body.trigger)
            kept = agent.trigger if new.get("kind", agent.kind) == agent.kind else {}
            changes["trigger"] = {k: v for k, v in {**kept, **new}.items() if v is not None}
        return await _shown(standing, person, await standing.edit(person, id, changes))

    @app.delete("/standing/{id}")
    async def delete(id: str, person: Person) -> dict[str, bool]:
        """A run it works on is stopped. The chat it worked in stays."""
        working = [r for r in await standing.runs(person, id, limit=1) if r.working]
        await standing.remove(person, id)
        for run in working:
            await reach.cancel((thread_key(person, run.chat), run.run_id))
        return {"deleted": True}

    @app.get("/standing/{id}/runs")
    async def runs(id: str, person: Person, page: Paged) -> dict[str, Any]:
        found, more = await page.of(partial(standing.runs, person, id), lambda r: (r.due_at, r.id))
        return {"runs": [_run_shown(r, standing.keystone.display) for r in found], "next": more}

    return clock


def _step_routes(app: FastAPI, standing: Standing) -> None:
    """What its person has it do."""

    @app.post("/standing/{id}/run", status_code=202)
    async def run(id: str, person: Person) -> dict[str, Any]:
        return _run_shown(await standing.run_now(person, id), standing.keystone.display)

    @app.post("/standing/{id}/confirm")
    async def confirm(id: str, person: Person) -> dict[str, Any]:
        return await _shown(standing, person, await standing.confirm(person, id))

    if standing.config.try_run:
        @app.post("/standing/{id}/try")
        async def try_out(id: str, person: Person) -> Tried:
            """It works once while the caller waits; `would` has what it would have changed or sent."""
            return await standing.try_out(person, id)

    @app.post("/standing/{id}/seen")
    async def seen(id: str, person: Person) -> dict[str, int]:
        """They looked at its chat: all it told counts as read."""
        return {"seen": await standing.seen(person, agent=(await standing.get(person, id)).id)}

    @app.post("/standing/{id}/pause")
    async def pause(id: str, person: Person) -> dict[str, Any]:
        return await _shown(standing, person, await standing.pause(person, id))

    @app.post("/standing/{id}/resume")
    async def resume(id: str, person: Person) -> dict[str, Any]:
        return await _shown(standing, person, await standing.resume(person, id))


def _hook_routes(app: FastAPI, standing: Standing) -> None:
    """How another system wakes one, with `standing.webhooks`."""
    def shown(id: str, secret: str) -> dict[str, str]:
        return {"path": f"/hooks/{id}", "secret": secret}

    @app.get("/standing/{id}/hook")
    async def hook(id: str, person: Person) -> dict[str, str]:
        """Where to call it, and the secret that signs a call."""
        return shown(id, await standing.hook(person, id))

    @app.post("/standing/{id}/hook")
    async def renew(id: str, person: Person) -> dict[str, str]:
        """Another secret; calls signed with the one before are refused from now on."""
        return shown(id, await standing.hook(person, id, anew=True))

    @app.post("/hooks/{id}", status_code=202)
    async def called(id: str, request: Request) -> dict[str, bool]:
        """Nobody is signed in here: who calls shows it by the signature. Without a right one nothing is said of
        whether there is such an agent."""
        if not standing.config.webhooks or not standing.keystone.features.standing:
            raise Refused(404, "hook.off", "webhooks are not switched on here")
        body = await body_within(request, LONGEST, "hook.too_long", "a call")
        taken = await standing.called(id, request.headers, body)
        if taken is None:
            raise Refused(401, "hook.unsigned", "the call is not signed as it has to be", fix=(
                "send webhook-id, webhook-timestamp (now) and webhook-signature, as Standard Webhooks says"))
        if not taken:
            raise Refused(409, "hook.not_now", "it takes no calls now: it is paused, or too many wait already",
                          retry_after=60)
        return {"accepted": True}


def _news_routes(app: FastAPI, standing: Standing) -> None:
    @app.get("/standing/news")
    async def news(person: Person, page: Paged, unseen: bool = False) -> dict[str, Any]:
        found, more = await page.of(partial(standing.news, person, unseen=unseen), lambda n: (n.at, n.id))
        return {"news": await _news_shown(standing, person, found), "next": more}

    @app.post("/standing/news/seen")
    async def seen(person: Person, body: Seen | None = None) -> dict[str, int]:
        return {"seen": await standing.seen(person, body.ids if body else None)}

    if standing.config.fewer:
        @app.post("/standing/news/{id}/fewer")
        async def fewer(id: str, person: Person, body: Fewer | None = None) -> dict[str, Any]:
            """Fewer like this: its standing agent as it is now, with `not_wanted`."""
            return await _shown(standing, person, await standing.fewer(person, id, body.note if body else ""))

        @app.delete("/standing/news/{id}/fewer")
        async def wanted_again(id: str, person: Person) -> dict[str, Any]:
            return await _shown(standing, person, await standing.wanted_again(person, id))

    @app.get("/standing/news/stream")
    async def stream(request: Request, person: Person, after: str | None = None) -> StreamingResponse:
        """News as it comes, each a `keystone.standing.told` event, from `Last-Event-ID` (or `?after=`) on, or from
        now."""
        async def told(found: list[News]) -> list[Event]:
            return [Event(type="standing.told", data=shown, at=n.at)
                    for n, shown in zip(found, await _news_shown(standing, person, found), strict=True)]

        return told_stream(request, after, partial(standing.news, person), told, standing.now)
