"""What a run holds beside its graph's checkpoint, kept so that the run can go on: its results, the person's answers,
its plans, what it has used, and which writes it had begun.

`KeptRuns` keeps runs that wait for the person in this process: after a restart such a run still goes on from its
checkpoint, but what it held is gone. `LastingRuns` keeps every run in the project's database, saved whenever a tool
ends, so it goes on in any process, after a wait of days or a crash."""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict
from typing import Any, Protocol

from keystone.agents.build import Builder
from keystone.agents.editions import TEAM, Editions, works_with
from keystone.agents.frame import RESERVED, TOOL_CALLS, WRITES
from keystone.agents.ledger import Ledger, Plan, Suggestion
from keystone.agents.members import CallOutcome
from keystone.agents.phases import PIECES
from keystone.agents.spending import PURSE, Purse
from keystone.core.depth import DEPTH
from keystone.core.errors import AnsweredError, PermissionDeniedError
from keystone.core.mailbox import Letter
from keystone.core.question import TOLD
from keystone.core.run import RunContext
from keystone.core.state import (
    ASKED_BY_AGENT,
    ELSEWHERE,
    ENTRY,
    PAGES_READ,
    PLANS,
    SENT,
    SETTLED,
    SKILLS_READ,
    TOLD_BY_AGENT,
    TRACE,
)
from keystone.storage import HeldRuns


class Runs(Protocol):
    """Where runs are kept between a question and its answer."""

    async def begin(self, ctx: RunContext, agent: str | None = None) -> None:
        """A new question to `agent`: what its chat holds is loaded, and a run that waited there is given up."""

    async def pause(self, ctx: RunContext) -> None:
        """The run waits for the person."""

    async def take(self, ctx: RunContext) -> RunContext:
        """The context the chat's waiting run goes on with: `ctx`, or the one it had, for `ctx`'s person."""

    async def carry_on(self, ctx: RunContext) -> None:
        """`ctx` gets back what the chat's run held when its process ended."""

    async def team(self, thread: str) -> Builder | None:
        """The agents in the versions the chat's run works with; None: those of now."""

    async def entry(self, thread: str) -> str | None:
        """The agent the chat's run was put to, where it is known."""

    async def forget(self, thread: str) -> None:
        """The chat is deleted."""


def _for(ctx: RunContext, owner: str) -> None:
    if ctx.principal.hashed_id() != owner:
        raise PermissionDeniedError("this run waits for someone else", fix="resume it as the person who asked (user=)")


class KeptRuns:
    """Runs that wait, kept in this process alone: of more than `most`, the oldest go."""

    def __init__(self, most: int = 1000) -> None:
        self.most = most
        self._kept: OrderedDict[str, tuple[RunContext, float]] = OrderedDict()
        self._lock = threading.Lock()

    async def begin(self, ctx: RunContext, agent: str | None = None) -> None:
        self.drop(ctx.thread_id or "")

    async def pause(self, ctx: RunContext) -> None:
        with self._lock:
            self._kept[ctx.thread_id or ""] = (ctx, time.monotonic())
            self._kept.move_to_end(ctx.thread_id or "")
            while len(self._kept) > self.most:
                self._kept.popitem(last=False)

    async def take(self, ctx: RunContext) -> RunContext:
        """The context it had, with the person as they are signed in now and the time it waited not counted."""
        thread = ctx.thread_id or ""
        with self._lock:
            if thread not in self._kept:
                return ctx
            kept, since = self._kept[thread]
            _for(ctx, kept.principal.hashed_id())
            del self._kept[thread]
        if kept.deadline is not None:
            kept.deadline += time.monotonic() - since
        kept.principal = ctx.principal
        return kept

    async def carry_on(self, ctx: RunContext) -> None:
        """Nothing outlives the process."""

    async def team(self, thread: str) -> Builder | None:
        with self._lock:
            kept = self._kept.get(thread)
        return kept[0].service(TEAM) if kept else None

    async def entry(self, thread: str) -> str | None:
        with self._lock:
            kept = self._kept.get(thread)
        return kept[0].service(ENTRY) if kept else None

    async def forget(self, thread: str) -> None:
        self.drop(thread)

    def drop(self, thread: str) -> None:
        with self._lock:
            self._kept.pop(thread, None)


class LastingRuns:
    """Runs kept in the database. A run that waits is also kept here, with the steps that still work beside it; it is
    used again if nobody took the run elsewhere meanwhile."""

    def __init__(self, held: HeldRuns, editions: Editions) -> None:
        self.held = held
        self.editions = editions
        self.here = KeptRuns()

    async def begin(self, ctx: RunContext, agent: str | None = None) -> None:
        self.here.drop(ctx.thread_id or "")
        ctx.store.load(await self.held.results(ctx.thread_id or ""))
        ctx.keeper = RunKeeper(ctx, self.held)
        await ctx.keeper.begin(self.editions.kept(ctx, agent))

    async def pause(self, ctx: RunContext) -> None:
        keeper = ctx.keeper
        if isinstance(keeper, RunKeeper):
            await keeper.wait()
            await self.here.pause(ctx)

    async def take(self, ctx: RunContext) -> RunContext:
        thread = ctx.thread_id or ""
        if (notes := await self.held.notes(thread)) is None:
            return ctx
        _for(ctx, notes["person"])
        taken = await self.held.take(thread)
        if taken is None:
            raise AnsweredError("nothing waits for this answer: it was given already")
        kept = await self.here.take(ctx)
        if kept is not ctx and isinstance(kept.keeper, RunKeeper) and kept.keeper.mark == taken.mark:
            kept.keeper.taken()
            return kept
        await self._restored(ctx, taken.notes)
        return ctx

    async def carry_on(self, ctx: RunContext) -> None:
        if (notes := await self.held.notes(ctx.thread_id or "")) is not None:
            _for(ctx, notes["person"])
            await self._restored(ctx, notes)

    async def team(self, thread: str) -> Builder | None:
        agents = await self.held.agents(thread)
        return self.editions.of(agents)[0] if agents else None

    async def entry(self, thread: str) -> str | None:
        return (await self.held.notes(thread) or {}).get(ENTRY)

    async def forget(self, thread: str) -> None:
        self.here.drop(thread)
        await self.held.forget(thread)

    async def _restored(self, ctx: RunContext, notes: dict[str, Any]) -> None:
        ctx.store.load(await self.held.results(ctx.thread_id or ""))
        restore(ctx, notes)
        if agents := await self.held.agents(ctx.thread_id or ""):
            works_with(ctx, *self.editions.of(agents))
        ctx.keeper = RunKeeper(ctx, self.held)
        ctx.keeper.taken()


class RunKeeper:
    """Saves one run as it works. Members of its team save the same run: `ctx` is the top agent's."""

    def __init__(self, ctx: RunContext, held: HeldRuns) -> None:
        self.ctx = ctx
        self.held = held
        self.mark: str | None = None
        """The wait the run is in, while it waits."""
        self._just_taken = False
        self._plans: dict[str, Any] | None = None
        self._lock = asyncio.Lock()

    async def begin(self, agents: dict[str, Any]) -> None:
        await self._save(None, agents=agents)

    def taken(self) -> None:
        self.mark, self._just_taken = None, True

    async def goes_on(self) -> None:
        """A run just taken does its first step: the wait it was in is over for good."""
        if self._just_taken:
            await self.save()

    async def save(self) -> None:
        await self._save(self.mark)

    async def wait(self) -> None:
        self.mark = uuid.uuid4().hex
        await self._save(self.mark, begins=True)

    async def hand_over(self) -> None:
        """This process is about to stop the run for another to go on with: its plans are kept as they stand now, not
        as stopping leaves them."""
        self._plans = notes_of(self.ctx)["plans"]
        await self.save()

    async def _save(self, waiting: str | None, *, begins: bool = False, agents: dict[str, Any] | None = None) -> None:
        async with self._lock:
            changes = self.ctx.store.take_changes()
            notes = notes_of(self.ctx)
            if self._plans is not None:
                notes["plans"] = self._plans
            try:
                await self.held.save(self.ctx.thread_id or "", notes, changes, waiting=waiting, begins=begins,
                                     agents=agents)
            except BaseException:
                self.ctx.store.mark_changed(changes)
                raise
            self._just_taken = False


def notes_of(ctx: RunContext) -> dict[str, Any]:
    """What a run needs to go on elsewhere, beside its results and its checkpoint."""
    said = ctx.services
    return {"person": ctx.principal.hashed_id(), "run_id": ctx.run_id, "question": said.get("question"),
            "by_agent": bool(said.get(ASKED_BY_AGENT)), TOLD_BY_AGENT: bool(said.get(TOLD_BY_AGENT)),
            "left": ctx.time_left(), "settled": list(said.get(SETTLED, [])),
            "calls": sorted(said.get(RESERVED, [])), "tool_calls": dict(said.get(TOOL_CALLS, {})),
            "writes": dict(said.get(WRITES, {})), "pieces": dict(said.get(PIECES, {})),
            "pages_read": list(said.get(PAGES_READ, [])),
            "skills_read": list(said.get(SKILLS_READ, [])),
            "elsewhere": dict(said.get(ELSEWHERE, {})), "told": list(said.get(TOLD, [])),
            SENT: list(said.get(SENT, [])), DEPTH: said.get(DEPTH),
            ENTRY: said.get(ENTRY), TRACE: said.get(TRACE),
            PURSE: said[PURSE].model_dump(mode="json") if PURSE in said else None,
            "letters": {call: [asdict(letter) for letter in letters] for call, letters in ctx.mailbox.unread().items()},
            "plans": {call: _plan_notes(book) for call, book in dict(said.get(PLANS, {})).items()}}


def restore(ctx: RunContext, notes: dict[str, Any]) -> None:
    """`ctx` as the run of these notes had it. Steps of a plan that still worked start again."""
    ctx.run_id = notes["run_id"]
    ctx.deadline = None if notes["left"] is None else time.monotonic() + notes["left"]
    ctx.services |= {"question": notes["question"], ASKED_BY_AGENT: notes.get("by_agent", False),
                     TOLD_BY_AGENT: notes.get(TOLD_BY_AGENT, False),
                     SETTLED: notes["settled"], WRITES: notes["writes"], PIECES: notes.get("pieces", {}),
                     RESERVED: set(notes["calls"]), TOOL_CALLS: notes["tool_calls"],
                     PAGES_READ: notes["pages_read"], SKILLS_READ: notes.get("skills_read", []),
                     ELSEWHERE: notes.get("elsewhere", {}),
                     TOLD: notes.get("told", []), SENT: notes.get(SENT, []), ENTRY: notes.get(ENTRY),
                     TRACE: notes.get(TRACE), DEPTH: notes.get(DEPTH),
                     PURSE: Purse.kept(notes.get(PURSE)),
                     PLANS: {call: _plan_from(kept) for call, kept in notes["plans"].items()}}
    for call, letters in notes["letters"].items():
        ctx.mailbox.put_back(call, [Letter(**letter) for letter in letters])


def _plan_notes(book: Ledger) -> dict[str, Any]:
    return {"plan": book.plan.model_dump(mode="json") if book.plan else None, "made": book.made,
            "status": dict(book.status), "calls": dict(book.calls), "asked": dict(book.asked),
            "outcomes": {step: asdict(outcome) for step, outcome in book.outcomes.items()},
            "reported": sorted(book.reported), "suggested": [asdict(s) for s in book.suggested]}


def _plan_from(kept: dict[str, Any]) -> Ledger:
    ended = {step: status for step, status in kept["status"].items() if status != "running"}
    return Ledger(plan=Plan.model_validate(kept["plan"]) if kept["plan"] else None, made=kept["made"], status=ended,
                  calls={step: call for step, call in kept["calls"].items() if step in ended},
                  asked={step: asked for step, asked in kept["asked"].items() if step in ended},
                  outcomes={step: CallOutcome(**outcome) for step, outcome in kept["outcomes"].items()},
                  reported=set(kept["reported"]), suggested=[Suggestion(**s) for s in kept.get("suggested", [])])
