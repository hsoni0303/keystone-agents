"""The standing agents of a Keystone: what their people do with them. An agent drafts one (`propose`), and only its
person sets it to work, changes it, stops it or deletes it. What it does by itself is in `keystone.standing.clock`."""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from keystone.core.check import team
from keystone.core.depth import NORMAL, depth_named
from keystone.core.errors import KeystoneError, NotFoundError, described, existing
from keystone.core.hashing import new_id
from keystone.core.pack import calendar_of
from keystone.core.plugins import build_impl, import_object
from keystone.core.principal import Principal, kept_person, owner_of, person_of, public_thread
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.specs import AgentSpec, GraphSpec, RemoteSpec
from keystone.core.standing import (
    Cause,
    News,
    NotWanted,
    Pause,
    Schedule,
    StandingAgent,
    StandingError,
    StandingRun,
    StandingStateError,
    TooManyError,
)
from keystone.core.state import ENTRY
from keystone.core.strict import Strict
from keystone.core.words import phrase
from keystone.standing.config import StandingConfig
from keystone.standing.ended import WorkEnded, set_up
from keystone.standing.hooks import WebhookTrigger, is_signed, new_secret, with_call
from keystone.standing.needs import Check, checked_needs, own_checks
from keystone.standing.propose import propose_tool
from keystone.standing.reading import person_for, read_as
from keystone.standing.repeating import Repeats
from keystone.standing.said import LAST, TOLD_THEM, told_them
from keystone.standing.triggers import OURS, TRIGGERS, Look, Seen, Trigger, kept_trigger, trigger_of
from keystone.standing.trying import Tried, nothing_kept, tried
from keystone.standing.updates import Feed, UpdatesTrigger
from keystone.storage import Change, LastingStanding, StandingHere, StandingStore
from keystone.storage.shared import PAGE, Place, StoreInUse
from keystone.tools import PROPOSE_STANDING

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.standing")

PersonAgain = Callable[[dict[str, Any]], Awaitable[Principal | None]]
"""Who a standing agent works for, with a fresh token; None when they must sign in first."""
Notify = Callable[[News, StandingAgent], Any]
LONGEST_NAME, LONGEST = 120, 4000
QUOTED, MOST_UNWANTED = 200, 10
"""Characters of a piece of news that is not wanted, and how many such."""
CHAT_OF = "standing-"
"""How the id of a chat begins that a standing agent has of its own."""
AT_DEPTH = phrase("{when}, {depth} work")


class Draft(Strict):
    """What a person asks for."""

    name: str
    goal: str
    trigger: dict[str, Any]
    """`kind` and its settings. Over HTTP, a figure or list to watch is named as it is held in a chat: `{thread_id,
    ref}`."""
    entry: str | None = None
    tell: Literal["changes", "always"] = "changes"
    drafts: bool = False
    asks: bool = False
    """It may ask the person, or for their approval, and then waits."""
    repeat: bool = False
    """Code gives its last answer again with new figures, where it can."""
    needs: list[str] = Field(default_factory=list)
    """What code looks for before each run, as `page: https://…`."""
    if_missing: Literal["tell", "skip", "retry"] = "tell"
    keep: bool = False
    """It goes on also when nobody reads what it tells (`standing.pause_unread`)."""
    depth: str | None = None
    """A step of the project's `depth:`."""


class Edited(Strict):
    """What a person changes; what is left out stays."""

    name: str | None = None
    goal: str | None = None
    trigger: dict[str, Any] | None = None
    tell: Literal["changes", "always"] | None = None
    drafts: bool | None = None
    asks: bool | None = None
    repeat: bool | None = None
    needs: list[str] | None = None
    if_missing: Literal["tell", "skip", "retry"] | None = None
    keep: bool | None = None
    depth: str | None = None


async def _as_kept(kept: dict[str, Any]) -> Principal | None:
    return person_of(kept)


@dataclass(frozen=True)
class Rules:
    """What this app allows, beside `StandingConfig`."""

    person: PersonAgain = _as_kept
    may: Callable[[Principal, str], bool] = lambda person, entry: True
    """Whether a person may use an agent now."""


DEFAULT_RULES = Rules()
"""Without a server: whoever had no token can be had again, and everybody may use every agent."""


class Standing:
    def __init__(self, keystone: Keystone, config: StandingConfig | Mapping[str, Any] | None = None, *,
                 store: StandingStore | None = None, now: Callable[[], datetime] = utcnow, rules: Rules | None = None
                 ) -> None:
        """`config`: the project's `standing:` section unless given. `store`: your own instead of the project's
        database (or this process, without one)."""
        self.keystone = keystone
        self.config, _ = settings_of(StandingConfig, "standing", keystone.project, config)
        self.now = now
        self.woken = asyncio.Event()
        """Something is to be looked at before the clock's next look (`wake`)."""
        self.rules = rules or DEFAULT_RULES
        self.feeds: dict[str, Feed] = {name: build_impl(impl) for name, impl in self.config.feeds.items()}
        """What people can follow all the time (the trigger `updates`)."""
        self.checks: dict[str, Check] = own_checks(keystone) | {
            name: build_impl(impl) for name, impl in self.config.needs.items()}
        """What can be looked for before a run (`needs`)."""
        self.on_proposed: list[Callable[[StandingAgent, str, Principal], Awaitable[None]]] = []
        """Each told of one that an agent proposed, and of the chat (its stored thread) it was proposed in."""
        keystone.on_run += [nothing_kept, self._told_them]
        keystone.builder.notes.append(told_them)
        self.kinds: dict[str, type[Trigger]] = {**OURS, **self._optional(), **keystone.services.get(TRIGGERS, {}), **{
            k: import_object(v) for k, v in self.config.triggers.items()}}
        self.notify: Notify | None = build_impl(self.config.notify) if self.config.notify else None
        self.store: StoreInUse[StandingStore] = StoreInUse(keystone, store, StandingHere, LastingStanding)
        keystone.services["standing"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.builder.defined_tools.setdefault(PROPOSE_STANDING, propose_tool(self))
        keystone.builder.extra_middleware.append(self._repeats)
        keystone.builder.forget()

    async def _told_them(self, ctx: RunContext) -> None:
        entry = self.keystone.agents.get(str(ctx.service(ENTRY)))
        if entry is not None and entry.role == "assistant" and not ctx.alone and not ctx.incognito:
            ctx.services[TOLD_THEM] = await self.news(ctx.principal, limit=LAST)

    def _optional(self) -> dict[str, type[Trigger]]:
        """The triggers that a project has only once its settings say so."""
        kinds: list[tuple[type[Trigger], object]] = [
            (UpdatesTrigger, self.feeds), (WebhookTrigger, self.config.webhooks), (WorkEnded, True)]
        return {kind.kind: kind for kind, on in kinds if on}

    def _repeats(self, spec: AgentSpec, builder: Any) -> list[Any]:
        return [Repeats(self, spec)] if spec.ending is not None and spec.name in self.entries() else []

    # what people do

    async def create(self, person: Principal, draft: Draft | Mapping[str, Any], *, id: str | None = None
                     ) -> StandingAgent:
        """Set one up that works from now on. `id`: code sets it up, once under this id, and it counts for nobody's
        limit."""
        agent = self._made(person, draft)
        if id is not None:
            agent = agent.model_copy(update={"id": id, "chat": f"{CHAT_OF}{id}", "by_code": True})
        agent = await self._started(agent, person)
        await (await self.store()).add(agent, most=self.config.max_per_person)
        return agent

    async def propose(self, person: Principal, draft: Draft | Mapping[str, Any], *, asked_in: str | None = None,
                      warnings: Sequence[str] = ()) -> StandingAgent:
        """Keep one as a proposal: it does nothing until its person confirms it. What it watches is read once, so that
        one that can't work is refused here."""
        agent = self._made(person, draft).model_copy(update={"state": "proposed", "asked_in": asked_in})
        _, seen = await self._first(agent, person)
        agent = agent.model_copy(update={"warnings": [*warnings, *([seen.note] if seen.note else [])]})
        await (await self.store()).add(agent, most=self.config.max_per_person)
        for told in self.on_proposed if asked_in is not None else ():
            await told(agent, str(asked_in), person)
        return agent

    async def check(self, person: Principal, draft: Draft | Mapping[str, Any], *, new: bool = True) -> StandingAgent:
        """The agent as it would begin, with when it would run; refused when it can't work, or, a `new` one, when the
        person has as many as they may. Nothing is kept."""
        agent, seen = await self._first(self._made(person, draft), person)
        there = sum(not a.by_code for a in await self.every(person)) if new else 0
        if there >= self.config.max_per_person:
            raise TooManyError(f"there are {there} standing agents already", fix="delete one first")
        return agent.model_copy(update={"warnings": [seen.note] if seen.note else []})

    async def tells_of_work(self, person: Principal, entry: str) -> bool:
        """Have the person told when work that `entry` gave away has ended; False when nobody will: they switched it
        off, or `entry` can't work by itself here."""
        return await set_up(self, person, entry)

    async def confirm(self, person: Principal, id: str) -> StandingAgent:
        agent = await self.get(person, id)
        if agent.state != "proposed":
            return agent
        return await self._restarted(person, agent, lambda a: a.state == "proposed", {"asked_in": None})

    async def edit(self, person: Principal, id: str, asked: Edited | Mapping[str, Any]) -> StandingAgent:
        asked = asked if isinstance(asked, Edited) else Edited.model_validate(dict(asked))
        agent = await self.get(person, id)
        changes = asked.model_dump(exclude_none=True)
        checked = self._made(person, {**agent.model_dump(include=set(Draft.model_fields)), **changes})
        changes = {k: getattr(checked, k) for k in changes}
        if "trigger" in changes and agent.state == "paused" and agent.paused and agent.paused.why != "signed_out":
            changed = agent.model_copy(update=changes)
            await self._first(changed, person)  # one that can't work is refused here
            changes["next_at"] = self._first_after(changed, agent.paused.until)
            return await self._changed(person, id, lambda a, _: a.model_copy(update=changes | {"warnings": []}))
        if "trigger" in changes and agent.state != "proposed":
            return await self._restarted(person, agent.model_copy(update=changes), lambda a: True,
                                         changes | {"warnings": []})
        return await self._changed(person, id, lambda a, _: a.model_copy(update=changes))

    async def pause(self, person: Principal, id: str, *, why: str = "person", words: str = "",
                    until: datetime | None = None) -> StandingAgent:
        """No more looks and runs. A run that is being worked on ends; one that waits is given up. `why`: a short name
        for the reason, the project's own too; `words`: the same as the person reads it; `until`: it goes on then."""
        now = self.now()

        def paused(agent: StandingAgent, run: StandingRun | None) -> Change:
            _must(agent, "on", "paused")
            stop = run.model_copy(update={"ended_at": now, "outcome": "cancelled"}) if run and not run.working else None
            return Change(agent.model_copy(update={
                "state": "paused", "paused": Pause(why=why, words=words, at=now, until=until), "due_at": None,
                "next_at": self._first_after(agent, until), "updated_at": now}), stop)

        return (await self._change(person, id, paused)).agent

    def _first_after(self, agent: StandingAgent, until: datetime | None) -> datetime | None:
        """When one that is paused until then looks again: at its first time from there on."""
        every = self.trigger(agent).every() if until else None
        if until is None or every is None:
            return until
        return calendar_of(self.keystone.pack).next(every, until - timedelta(seconds=1))

    async def pause_all(self, person: Principal) -> list[StandingAgent]:
        """Every one that works. `resume_all` goes on with these, and not with those the person paused one by one."""
        return [await self.pause(person, a.id, why="all") for a in await self.every(person) if a.state == "on"]

    async def resume_all(self, person: Principal) -> list[StandingAgent]:
        """Each that can go on does. One that can't, as its time has passed, stays paused and says why."""
        found = []
        for a in await self.every(person):
            if a.state == "paused" and a.paused is not None and a.paused.why == "all":
                try:
                    found.append(await self._restarted(person, a, lambda now: now.state == "paused", {}, on=True))
                except KeystoneError as exc:
                    found.append(await self._troubled(person, a.id, exc.advice))
        return found

    async def _troubled(self, person: Principal, id: str, why: str) -> StandingAgent:
        return await self._changed(person, id, lambda a, _: a.model_copy(update={"trouble": why}))

    async def every(self, person: Principal) -> list[StandingAgent]:
        """All of the person's, however many pages they are."""
        found: list[StandingAgent] = []
        while page := await self.page(person, after=(found[-1].created_at, found[-1].id) if found else None):
            found += page
        return found

    async def resume(self, person: Principal, id: str) -> StandingAgent:
        """Go on from now: what it watches is looked at anew, and what happened meanwhile is not made up for."""
        agent = await self.get(person, id)
        _must(agent, "on", "paused")
        return await self._restarted(person, agent, lambda a: a.state != "proposed", {})

    async def run_now(self, person: Principal, id: str) -> StandingRun:
        """Run it once now; when it runs next stays as it is."""
        agent, now = await self.get(person, id), self.now()
        self._allowed(person, agent.entry)

        def starts(agent: StandingAgent, run: StandingRun | None) -> Change:
            if agent.state == "proposed":
                raise StandingStateError("it is only proposed", fix="confirm it first")
            if run is not None and run.working:
                raise StandingStateError("it is running already")
            if run is not None and run.asked_at is not None:
                raise StandingStateError("it waits for your answer in its chat")
            run = run or new_run(agent, Cause(
                kind="now", words="Its person asked for it.", hint=self._otherwise(agent)), now)
            return Change(agent.model_copy(update={"person": kept_person(person)}), run.model_copy(
                update={"ready_at": now}))

        change = await self._change(person, id, starts)
        assert change.run is not None
        return change.run

    async def try_out(self, person: Principal, id: str) -> Tried:
        """What it would do now, a proposal too: it works once, and what it would change or send is noted, not done."""
        agent = await self.get(person, id)
        self._allowed(person, agent.entry)
        return await tried(self, person, agent)

    async def wake(self, owner: Principal | str, kind: str) -> int:
        """Look at a person's triggers of this kind now, for something happened that they watch: a piece of work
        ended, a message came. `owner`: the person, or their hashed id. Returns how many are looked at."""
        store, now, woken = await self.store(), self.now(), 0

        def rule(agent: StandingAgent, _: StandingRun | None) -> Change:
            return Change(agent.model_copy(update={"next_at": now}) if agent.state == "on" else agent)

        after = None
        while page := await store.page(owner if isinstance(owner, str) else owner.hashed_id(), after=after):
            after = page[-1].created_at, page[-1].id
            for agent in page:
                if agent.state == "on" and agent.kind == kind and await store.change(agent.id, rule):
                    woken += 1
        if woken:
            self.woken.set()
        return woken

    async def hook(self, person: Principal, id: str, *, anew: bool = False) -> str:
        """The secret that calls of its webhook are signed with, made when it is first asked for; `anew`: the one
        before counts no more."""
        def secret(agent: StandingAgent, _: StandingRun | None) -> StandingAgent:
            if agent.kind != WebhookTrigger.kind:
                raise StandingStateError("it has no webhook", fix="give it the trigger `webhook`")
            return agent.model_copy(update={"hook": new_secret()}) if anew or agent.hook is None else agent

        return str((await self._changed(person, id, secret)).hook)

    async def called(self, id: str, headers: Mapping[str, str], body: bytes) -> bool | None:
        """Somebody calls the webhook of a standing agent. None: nobody who may. False: it takes no call now. Else it
        is looked at now, and runs when it can."""
        agent = await (await self.store()).get(id)
        if agent is None or agent.hook is None or WebhookTrigger.kind not in self.kinds or not is_signed(
                agent.hook, headers, body, self.now()):
            return None
        taken = False

        def rule(there: StandingAgent, _: StandingRun | None) -> Change:
            nonlocal taken
            watch = with_call(there.watch, headers["webhook-id"], body.decode("utf-8", "replace"))
            taken = there.state == "on" and there.kind == WebhookTrigger.kind and watch is not None
            return Change(there.model_copy(update={"watch": watch, "next_at": self.now()}) if taken else there)

        await (await self.store()).change(id, rule)
        if taken:
            self.woken.set()
        return taken

    async def remove(self, person: Principal, id: str) -> None:
        """With its runs and its news. The chat it worked in stays until its person deletes it."""
        agent = await self.get(person, id)
        await (await self.store()).remove(agent.id)

    async def get(self, person: Principal, id: str) -> StandingAgent:
        found = await (await self.store()).get(id)
        if found is None or found.owner != person.hashed_id():
            raise NotFoundError(f"no standing agent '{id}'")
        return found

    async def page(self, person: Principal, *, limit: int = PAGE, after: Place | None = None) -> list[StandingAgent]:
        return await (await self.store()).page(person.hashed_id(), limit=limit, after=after)

    async def runs(self, person: Principal, id: str, *, limit: int = PAGE, after: Place | None = None
                   ) -> list[StandingRun]:
        agent = await self.get(person, id)
        return await (await self.store()).runs(agent.id, limit=limit, after=after)

    async def news(self, person: Principal, *, unseen: bool = False, limit: int = PAGE, after: Place | None = None
                   ) -> list[News]:
        """What the person was told, the newest first."""
        return await (await self.store()).news(person.hashed_id(), unseen=unseen, limit=limit, after=after)

    async def fewer(self, person: Principal, news: str, note: str = "") -> StandingAgent:
        """They want fewer messages like this one. `note`: what is too much, in their words."""
        about, after = None, None
        while about is None and (page := await self.news(person, after=after)):
            about, after = next((n for n in page if n.id == news), None), (page[-1].at, page[-1].id)
        about = existing(about, f"news '{news}'")
        line = NotWanted(id=news, text=" ".join(about.text.split())[:QUOTED], note=" ".join(note.split())[:QUOTED])

        def rule(agent: StandingAgent, _: StandingRun | None) -> StandingAgent:
            others = [n for n in agent.not_wanted if n.id != news]
            if len(others) >= MOST_UNWANTED:
                raise StandingError(f"it leaves out {MOST_UNWANTED} kinds of news already",
                                    fix="take one back, or change what it does")
            return agent.model_copy(update={"not_wanted": [*others, line], "script": None})

        return await self._changed(person, about.agent, rule)

    async def wanted_again(self, person: Principal, news: str) -> StandingAgent:
        """They take that back."""
        found = next((a for a in await self.every(person) if any(n.id == news for n in a.not_wanted)), None)
        return await self._changed(person, existing(found, f"'{news}' among what is not wanted").id,
                                   lambda a, _: a.model_copy(update={
                                       "not_wanted": [n for n in a.not_wanted if n.id != news]}))

    async def seen(self, person: Principal, ids: Sequence[str] | None = None, *, agent: str | None = None) -> int:
        """They saw these, or all there is, or all of one agent."""
        return await (await self.store()).seen(person.hashed_id(), self.now(), ids, agent=agent)

    # what is checked, and how one starts

    def entries(self) -> list[str]:
        """The agents that may work by themselves."""
        return entries_of(self.keystone, self.config)

    def proposes(self, name: str) -> bool:
        """Whether the agent, or someone in its team, can propose standing agents."""
        return self.keystone.builder.team_has(name, "standing")

    def trigger(self, agent: StandingAgent) -> Trigger:
        return trigger_of(agent.trigger, self.kinds)

    def words(self, agent: StandingAgent) -> str:
        """When it runs, and how deep it works then, as its person reads it."""
        when, display = self.trigger(agent).words(self.keystone.display), self.keystone.display
        return when if agent.depth in (None, NORMAL) else display.say(AT_DEPTH, when=when, depth=agent.depth)

    def _otherwise(self, agent: StandingAgent) -> str:
        """What a run that its person starts by hand waits for on other days: its goal may speak of it."""
        try:
            return f"Without that it runs by itself: {self.words(agent)}."
        except StandingError:
            return ""

    def _allowed(self, person: Principal, entry: str) -> None:
        entries = self.entries()
        if entry not in entries:
            raise StandingError(f"'{entry}' can't work by itself here",
                                fix=f"use one of: {', '.join(entries)}" if entries else "name it in standing.agents")
        if not self.rules.may(person, entry):
            raise StandingError(f"you may not use '{entry}'")

    def _made(self, person: Principal, draft: Draft | Mapping[str, Any]) -> StandingAgent:
        """The record of what a person asks for, checked."""
        draft = draft if isinstance(draft, Draft) else Draft.model_validate(dict(draft))
        name, goal = " ".join(draft.name.split())[:LONGEST_NAME], draft.goal.strip()
        if not name or not goal or len(goal) > LONGEST:
            raise StandingError(f"it needs a name, and a goal of at most {LONGEST:,} characters")
        entries = self.entries()
        entry = draft.entry or (entries[0] if entries else "")
        self._allowed(person, entry)
        trigger = trigger_of(draft.trigger, self.kinds)
        if (every := trigger.every()) is not None:
            self._often(every)
        depth_named(self.keystone.builder.depths, draft.depth)
        id_, now = new_id(), self.now()
        return StandingAgent(id=id_, owner=person.hashed_id(), person=kept_person(person), name=name, goal=goal,
                             entry=entry, trigger=kept_trigger(trigger), tell=draft.tell, drafts=draft.drafts,
                             asks=draft.asks, repeat=draft.repeat, keep=draft.keep, depth=draft.depth,
                             needs=checked_needs(draft.needs, self.checks), if_missing=draft.if_missing,
                             chat=f"{CHAT_OF}{id_}", created_at=now, updated_at=now)

    def _often(self, every: Schedule) -> None:
        least = timedelta(minutes=self.config.min_minutes)
        first = every.next(self.now())
        for _ in every.at if every.minutes is None else (1,):
            after = every.next(first)
            if after - first < least:
                raise StandingError(f"that is more often than every {self.config.min_minutes} minutes",
                                    fix="look less often")
            first = after

    async def look(self, agent: StandingAgent, person: PersonAgain, *, first: bool = False) -> Seen:
        """One look of its trigger, as its person."""
        return await self.trigger(agent).check(Look(
            now=self.now(), due=None if first else agent.due_at, seen={} if first else agent.watch, first=first,
            display=self.keystone.display,
            pack=self.keystone.pack, services=self.keystone.services, person=lambda: person_for(agent, person),
            read=read_as(self.keystone, agent, person, self.now)))

    async def _first(self, agent: StandingAgent, person: Principal) -> tuple[StandingAgent, Seen]:
        async def here(_: dict[str, Any]) -> Principal:
            return person

        try:
            seen = await self.look(agent, here, first=True)
        except KeystoneError:
            raise
        except Exception as exc:
            log.warning("a trigger failed at its first look", exc_info=exc)
            raise StandingError(f"what it would watch can't be read: {described(exc)}") from exc
        return agent.model_copy(update={"watch": seen.seen, "next_at": seen.next_at}), seen

    async def _started(self, agent: StandingAgent, person: Principal, *, on: bool = False) -> StandingAgent:
        """The agent as it goes to work: looked at once, by a person who can be had again when they are away."""
        kept = kept_person(person)
        again = await self.rules.person(kept)
        if again is None or again.hashed_id() != agent.owner:
            raise StandingError("this app can't read your data while you are away, so nothing can run for you then",
                                fix="the app's auth provider needs `again(person)`, which gives a fresh sign-in")
        agent, seen = (agent.model_copy(update={"next_at": self.now()}), Seen(next_at=None)) if on else \
            await self._first(agent, person)
        return agent.model_copy(update={
            "state": "on", "paused": None, "person": kept, "due_at": None, "failures": 0,
            "trouble": None, "updated_at": self.now(),
            "warnings": [seen.note] if seen.note else []})

    async def _restarted(self, person: Principal, agent: StandingAgent, fits: Callable[[StandingAgent], bool],
                         changes: Mapping[str, Any], *, on: bool = False) -> StandingAgent:
        """Set to work, or to work in another way, from now on; `on`: from where it stood, if its trigger can."""
        self._allowed(person, agent.entry)
        ready = await self._started(agent, person, on=on and self.trigger(agent).catches_up)
        new = {k: getattr(ready, k) for k in ("state", "paused", "person", "failures", "trouble", "watch", "next_at",
                                              "due_at", "updated_at", "warnings")} | dict(changes)

        def rule(now: StandingAgent, run: StandingRun | None) -> Change:
            if not fits(now):
                raise StandingStateError("it was changed meanwhile")
            if known := now.watch.get("ids"):  # a call that came before is still known when it is sent again
                new["watch"] = {**new["watch"], "ids": known}
            waits = run.model_copy(update={"ready_at": self.now()}) if run and run.started_at is None else None
            return Change(now.model_copy(update=new), waits)

        return (await self._change(person, agent.id, rule, most=self.config.max_per_person)).agent

    async def _changed(self, person: Principal, id: str,
                       rule: Callable[[StandingAgent, StandingRun | None], StandingAgent]) -> StandingAgent:
        return (await self._change(person, id, lambda a, r: Change(rule(a, r).model_copy(
            update={"updated_at": self.now()})))).agent

    async def _change(self, person: Principal, id: str, rule: Callable[[StandingAgent, StandingRun | None], Change],
                      *, most: int | None = None) -> Change:
        await self.get(person, id)
        return existing(await (await self.store()).change(id, rule, most=most), f"standing agent '{id}'")

    async def _chat_deleted(self, thread: str) -> None:
        """What was proposed in the chat goes; a standing agent whose own chat it was goes on in a new one."""
        await (store := await self.store()).leave_chat(thread)
        if (found := await self.of_chat(thread)) is not None:
            await store.change(found.id, lambda a, _: Change(a.model_copy(
                update={"chat": f"{CHAT_OF}{a.id}-{uuid.uuid4().hex[:6]}"})))

    async def of_chat(self, thread: str) -> StandingAgent | None:
        """The standing agent whose own chat a stored one is."""
        chat = public_thread(thread)
        if not chat.startswith(CHAT_OF):
            return None
        found = await (await self.store()).get(chat.split("-")[1])
        return found if found is not None and (found.owner, found.chat) == (owner_of(thread), chat) else None

    async def not_repeated(self, agent: StandingAgent, why: str) -> None:
        """Its answer could not be given again: the agent's next one is to be."""
        await (await self.store()).change(agent.id, lambda a, _: Change(a.model_copy(
            update={"script": None, "not_repeated": why})))

    async def tell(self, news: Sequence[News], agent: StandingAgent) -> None:
        """Pass on what is in the person's list by now. That this fails takes nothing back."""
        for one in news if self.notify is not None else ():
            try:
                told = self.notify(one, agent) if self.notify is not None else None
                if inspect.isawaitable(told):
                    await told
            except Exception:
                log.exception("the news of standing agent %s was not passed on", agent.id)


def free_members(entry: str, agents: Mapping[str, AgentSpec]) -> list[str]:
    """Who in an agent's team can't be kept from acting: their graphs are not made here."""
    return [s.name for s in team(entry, dict(agents)) if isinstance(s, GraphSpec | RemoteSpec)]


def entries_of(keystone: Keystone, config: StandingConfig) -> list[str]:
    if config.agents is not None:
        return [n for n in config.agents if n in keystone.agents]
    asked = keystone.entry or [keystone.agent().name]
    return [n for n in asked if n in keystone.agents and not free_members(n, keystone.agents)]


def _must(agent: StandingAgent, *states: str) -> None:
    if agent.state not in states:
        raise StandingStateError({"proposed": "it is only proposed: confirm it first",
                                  "done": "its time has passed: change when it runs"}.get(agent.state, "not now"))


def new_run(agent: StandingAgent, cause: Cause, now: datetime) -> StandingRun:
    return StandingRun(id=uuid.uuid4().hex[:16], agent=agent.id, owner=agent.owner, chat=agent.chat, cause=cause,
                       due_at=now, ready_at=now)
