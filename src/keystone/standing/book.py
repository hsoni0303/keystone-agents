"""The standing agents of a Keystone: what their people do with them. An agent drafts one (`propose`), and only its
person sets it to work, changes it, stops it or deletes it. What it does by itself is in `keystone.standing.clock`."""

from __future__ import annotations

import inspect
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from keystone.core.check import team
from keystone.core.errors import KeystoneError, NotFoundError, described, existing
from keystone.core.hashing import new_id
from keystone.core.plugins import build_impl, import_object
from keystone.core.principal import Principal, kept_person, owner_of, person_of, public_thread
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.core.specs import AgentSpec, GraphSpec, RemoteSpec
from keystone.core.standing import (
    Cause,
    News,
    Pause,
    Schedule,
    StandingAgent,
    StandingError,
    StandingRun,
    StandingStateError,
)
from keystone.core.strict import Strict
from keystone.standing.config import StandingConfig
from keystone.standing.propose import propose_tool
from keystone.standing.reading import person_for, read_as
from keystone.standing.repeating import Repeats
from keystone.standing.triggers import OURS, TRIGGERS, Look, Seen, Trigger, kept_trigger, trigger_of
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
    repeat: bool = False
    """Code gives its last answer again with new figures, where it can."""


class Edited(Strict):
    """What a person changes; what is left out stays."""

    name: str | None = None
    goal: str | None = None
    trigger: dict[str, Any] | None = None
    tell: Literal["changes", "always"] | None = None
    drafts: bool | None = None
    repeat: bool | None = None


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
        self.rules = rules or DEFAULT_RULES
        self.kinds: dict[str, type[Trigger]] = {**OURS, **keystone.services.get(TRIGGERS, {}), **{
            k: import_object(v) for k, v in self.config.triggers.items()}}
        self.notify: Notify | None = build_impl(self.config.notify) if self.config.notify else None
        self.store: StoreInUse[StandingStore] = StoreInUse(keystone, store, StandingHere, LastingStanding)
        keystone.services["standing"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.builder.defined_tools.setdefault(PROPOSE_STANDING, propose_tool(self))
        keystone.builder.extra_middleware.append(self._repeats)
        keystone.builder.forget()

    def _repeats(self, spec: AgentSpec, builder: Any) -> list[Any]:
        return [Repeats(self, spec)] if spec.ending is not None and spec.name in self.entries() else []

    # what people do

    async def create(self, person: Principal, draft: Draft | Mapping[str, Any]) -> StandingAgent:
        """Set one up that works from now on."""
        agent = self._made(person, draft)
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
        return agent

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
        if "trigger" in changes and agent.state != "proposed":
            return await self._restarted(person, agent.model_copy(update=changes), lambda a: True,
                                         changes | {"warnings": []})
        return await self._changed(person, id, lambda a, _: a.model_copy(update=changes))

    async def pause(self, person: Principal, id: str, *, why: Literal["person", "all"] = "person") -> StandingAgent:
        """No more looks and runs. A run that is being worked on ends; one that waits is given up."""
        now = self.now()

        def paused(agent: StandingAgent, run: StandingRun | None) -> Change:
            _must(agent, "on", "paused")
            stop = run.model_copy(update={"ended_at": now, "outcome": "cancelled"}) if run and not run.working else None
            return Change(agent.model_copy(update={
                "state": "paused", "paused": Pause(why=why, at=now), "next_at": None, "updated_at": now}), stop)

        return (await self._change(person, id, paused)).agent

    async def pause_all(self, person: Principal) -> list[StandingAgent]:
        """Every one that works. `resume_all` goes on with these, and not with those the person paused one by one."""
        return [await self.pause(person, a.id, why="all") for a in await self.every(person) if a.state == "on"]

    async def resume_all(self, person: Principal) -> list[StandingAgent]:
        return [await self.resume(person, a.id) for a in await self.every(person)
                if a.state == "paused" and a.paused is not None and a.paused.why == "all"]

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
            run = run or new_run(agent, Cause(kind="now", words="Its person asked for it."), now)
            return Change(agent.model_copy(update={"person": kept_person(person)}), run.model_copy(
                update={"ready_at": now}))

        change = await self._change(person, id, starts)
        assert change.run is not None
        return change.run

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

    async def seen(self, person: Principal, ids: Sequence[str] | None = None) -> int:
        return await (await self.store()).seen(person.hashed_id(), self.now(), ids)

    # what is checked, and how one starts

    def entries(self) -> list[str]:
        """The agents that may work by themselves."""
        return entries_of(self.keystone, self.config)

    def proposes(self, name: str) -> bool:
        """Whether the agent, or someone in its team, can propose standing agents."""
        return self.keystone.builder.team_has(name, "standing")

    def trigger(self, agent: StandingAgent) -> Trigger:
        return trigger_of(agent.trigger, self.kinds)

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
        id_, now = new_id(), self.now()
        return StandingAgent(id=id_, owner=person.hashed_id(), person=kept_person(person), name=name, goal=goal,
                             entry=entry, trigger=kept_trigger(trigger), tell=draft.tell, drafts=draft.drafts,
                             repeat=draft.repeat, chat=f"standing-{id_}", created_at=now, updated_at=now)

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
            now=self.now(), seen={} if first else agent.watch, first=first, display=self.keystone.display,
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

    async def _started(self, agent: StandingAgent, person: Principal) -> StandingAgent:
        """The agent as it goes to work: looked at once, by a person who can be had again when they are away."""
        kept = kept_person(person)
        again = await self.rules.person(kept)
        if again is None or again.hashed_id() != agent.owner:
            raise StandingError("this app can't read your data while you are away, so nothing can run for you then",
                                fix="the app's auth provider needs `again(person)`, which gives a fresh sign-in")
        agent, seen = await self._first(agent, person)
        return agent.model_copy(update={
            "state": "on", "paused": None, "person": kept, "failures": 0, "trouble": None, "updated_at": self.now(),
            "warnings": [seen.note] if seen.note else []})

    async def _restarted(self, person: Principal, agent: StandingAgent, fits: Callable[[StandingAgent], bool],
                         changes: Mapping[str, Any]) -> StandingAgent:
        """Set to work, or to work in another way, from now on."""
        self._allowed(person, agent.entry)
        ready = await self._started(agent, person)
        new = {k: getattr(ready, k) for k in ("state", "paused", "person", "failures", "trouble", "watch", "next_at",
                                              "updated_at", "warnings")} | dict(changes)

        def rule(now: StandingAgent, run: StandingRun | None) -> Change:
            if not fits(now):
                raise StandingStateError("it was changed meanwhile")
            waits = run.model_copy(update={"ready_at": self.now()}) if run and not run.working else None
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
                update={"chat": f"standing-{a.id}-{uuid.uuid4().hex[:6]}"})))

    async def of_chat(self, thread: str) -> StandingAgent | None:
        """The standing agent whose own chat a stored one is."""
        chat = public_thread(thread)
        if not chat.startswith("standing-"):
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
