"""`work_status`, `follow_up` and `change_work`: an agent sees the work it gave to others and what runs by itself for
the person, says something to the agents at work, and stops or changes any of it. A job changes, and anything is
deleted, only on the person's yes."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal
from zoneinfo import ZoneInfo

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from keystone.channels.rules import ChannelError, opened_by_agent
from keystone.channels.work import Talk, Work
from keystone.context.recall import said_in
from keystone.core.dates import weekday_and_day
from keystone.core.display import moment
from keystone.core.errors import KeystoneError
from keystone.core.finding import has, words_in
from keystone.core.holding import hold, refused, view_of
from keystone.core.pack import calendar_of
from keystone.core.question import NO_SAID, YES_SAID, agreed, without_yes
from keystone.core.references import Resolved, resolve
from keystone.core.results import Result, utcnow
from keystone.core.run import RunContext, current
from keystone.core.state import person_words
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.core.views import SMALL_ROWS, shortened
from keystone.core.words import phrase
from keystone.tools.period import day_of
from keystone.verify.given import given_along

if TYPE_CHECKING:
    from keystone.channels.book import Channels

BEFORE = "work_before"
"""The service with the work whose results this piece needs, each with its answer (`Threads.answer`) or None."""
HANDED_IN = ("The work before this one has ended and handed in what follows. Build on it: use its figures by their "
             "references, and don't read again what stands there.")
THERE = "work_there"
"""The service with the work that agents of this person have, as it stood when the question came."""
LATELY, MOST_SHOWN = timedelta(days=7), 8
MOST_READ, LONGEST_ANSWER, LONGEST_NEWS = 3, 6_000, 800
"""How many ended pieces are read without being named, and how much of each answer, and of each piece of news."""
SAID_CHARS = 8_000
HOUR = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
STANDS: Final = {"queued": "waits its turn", "held": "waits for other work, which waits for the person",
          "working": "at work", "finished": "finished", "failed": "failed",
                 "waiting": "waits for the person's answer in its chat", "cancelled": "was stopped", "over": "ended"}
Change = Literal["stop", "resume", "change", "delete"]
GO_ON = phrase("Go on with this.")
TO_CHANGE, TO_DELETE = phrase("Change “{name}” to: {how}?"), phrase("Delete “{name}”? It can't be brought back.")
AT, DEPTH_SAID = phrase("at {times}"), phrase("{depth} work")
Shown = tuple[str, dict[str, Any]]


class Asked(BaseModel):
    name: str = Field(description="its name, or the words of it that the person used")
    change: Change = Field(description=(
        "stop: work ends, a job is paused; resume: go on with it; change: a job's time of day, depth or name; delete"))
    at: list[str] = Field(default_factory=list, description="change: the new times of day, as 09:00")
    depth: str | None = Field(default=None, description="change: how deep it is to work from now on")
    until: str | None = Field(default=None, description=(
        "stop, for a job: the day from which it goes on by itself, as monday or 2027-03-01"))
    new_name: str | None = Field(default=None, max_length=80, description="change: what it is to be called")


def following_tools(channels: Channels) -> list[BaseTool]:
    return [_work_status(channels), _follow_up(channels), _change_work(channels)]


def seen_from(ctx: RunContext, works: Sequence[Work]) -> list[Work]:
    """Those an agent may speak of in this chat: of incognito ones only its own."""
    return [w for w in works if not w.incognito or w.placed.asked_in == ctx.thread_id]


def work_there(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after each question to an agent that can follow work: what there is of it (a context provider)."""
    since = utcnow() - LATELY
    lately = [w for w in seen_from(ctx, ctx.service(THERE) or []) if w.placed.created_at >= since][:MOST_SHOWN]
    if not lately or ctx.frame.depth > 0:
        return None
    return "\n".join(["Work in chats of its own, the newest first:", *(
        f"- “{w.title}” ({w.agent}): {STANDS[w.state]}" for w in lately)])


def handed_in(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    """What stands after the question of a piece of work that others came before: what those found (a context
    provider)."""
    before: list[tuple[Work, tuple[RunContext, dict[str, Any]] | None]] = ctx.service(BEFORE) or []
    if not before or ctx.frame.depth > 0:
        return None
    return "\n".join([HANDED_IN, *(
        f"“{work.title}”: there is no result, it {STANDS[work.state]}. Say what is missing." if found is None
        else f"“{work.title}”:\n{view_of(ctx, held_answer(ctx, work, *found))[0]}" for work, found in before)])


def _name(thing: Any) -> str:
    return str(thing.title if isinstance(thing, Work | Talk) else thing.name)


def _called[T](name: str, things: Sequence[T]) -> list[T]:
    """Those of that name; without one, those with all its words."""
    wanted, words = name.strip().strip("“”\"'").casefold(), words_in(name)
    return [t for t in things if _name(t).casefold() == wanted] or [
        t for t in things if words and has(words_in(_name(t)), words)]


def one_of[T](name: str, things: Sequence[T], *, first: Sequence[T] = (), fix: str = "") -> T:
    """The one thing of that name; `first`: where to look for it before."""
    found = _called(name, first) or _called(name, things)
    if len(found) == 1:
        return found[0]
    names = ", ".join(f"“{_name(t)}”" for t in (found or things)[:MOST_SHOWN])
    if found:
        raise ChannelError(f"several are called something like '{name}': {names}", fix="ask the person which one")
    raise ChannelError(f"nothing is called '{name}'", fix=f"there is: {names or 'nothing yet'}. {fix}".strip())


def _outside(ctx: RunContext, refs: Sequence[str]) -> bool:
    return any(f.result.outside for ref in refs if (f := resolve(ref, ctx.results)) is not None)


def figures_at(refs: Sequence[str], there: RunContext) -> list[Resolved]:
    """The figures at these places of what a run holds."""
    return [f for ref in refs if (f := resolve(ref, there.results)) is not None and f.is_figure][:SMALL_ROWS]


def answer_in(final: Mapping[str, Any]) -> str:
    """What the record of an answer says."""
    return said_in({"answer": final.get("object") or final.get("text"), "text": final.get("text")})


async def _held(ctx: RunContext, channels: Channels, work: Work) -> Result:
    return held_answer(ctx, work, *await channels.at_work().answer(ctx.principal, work))


def held_answer(ctx: RunContext, work: Work | Talk, there: RunContext, final: dict[str, Any], *,
                source: str = "work_status") -> Result:
    """What came of a piece of work or of a chat, held here: its answer, and the figures in it with their units.
    `there`, `final`: what `Threads.answer` gives."""
    refs = list(final.get("figures") or {})
    found = figures_at(refs, there)
    figures = [{"what": f.meaning or f.ref.rpartition(".")[2], "value": f.value} for f in found]
    read = min((f.result.measured_at for f in found if f.result.measured_at), default=None)
    text = answer_in(final)
    value = {"title": work.title, "stands": STANDS[work.state], "answer": shortened(text, LONGEST_ANSWER),
             **({"figures": figures} if figures else {})}
    said = [f"its figures were read {moment(read, 'datetime', ctx.display)}"] if read is not None else []
    return hold(ctx, value, source=source, args={"thread": work.id}, lists={}, caveats=said,
                units={f"figures[{n}].value": f.unit for n, f in enumerate(found) if f.unit},
                outside=_outside(there, refs))


async def _overview(ctx: RunContext, channels: Channels, works: Sequence[Work]) -> dict[str, Any]:
    person = ctx.principal
    standing: Any = channels.keystone.services.get("standing")
    jobs = await standing.every(person) if standing is not None else []
    news = await standing.news(person, unseen=True, limit=MOST_SHOWN) if standing is not None else []

    def at(when: Any) -> str | None:
        return moment(when, "datetime", ctx.display) if when is not None else None

    return {
        "work": [{"name": w.title, "agent": w.agent, "stands": STANDS[w.state], "begun": at(w.placed.created_at)}
                 for w in works[:MOST_SHOWN]],
        "jobs": [{"name": a.name, "runs": standing.words(a), "stands": a.state, "next": at(a.next_at),
                  "trouble": a.trouble} for a in jobs],
        "news_not_yet_read": [{"from": n.name, "at": at(n.at), "text": shortened(n.text, LONGEST_NEWS)} for n in news],
        "waits_for_the_person": await channels.at_work().waiting(person)}


def _work_status(channels: Channels) -> BaseTool:
    async def work_status(
            runtime: Runtime,
            names: Annotated[list[str], Field(description=(
                "only these pieces of work, by name; leave out for everything there is"))] = [],  # noqa: B006
    ) -> Shown:
        """What the person's agents are doing and what came of it: work in chats of its own, with its results once it
        has ended, jobs with their next time, news not yet read, and what waits for the person. For "what's the
        update?", and before you say how some work stands."""
        ctx = current(runtime)
        try:
            works = seen_from(ctx, await channels.work(ctx.principal))
            read = [one_of(name, works, fix="Call it without names to see everything") for name in names]
            shown = [] if names else [view_of(ctx, hold(ctx, await _overview(ctx, channels, works), lists={},
                                                        source="work_status"))]
            since = utcnow() - LATELY
            ended = read or [w for w in works if w.state == "finished" and w.placed.created_at >= since][:MOST_READ]
            for work in ended:
                shown.append(view_of(ctx, await _held(ctx, channels, work)) if work.state == "finished"
                             else (f"“{work.title}” {STANDS[work.state]}: there is no result.", {}))
        except KeystoneError as exc:
            return refused(f"Not read: {exc.advice}")
        ids = [id for _, artifact in shown for id in artifact.get("result_ids", [])]
        return "\n".join(text for text, _ in shown), {"result_ids": ids}

    return own_tool(work_status, holds=True, polled=True)


def _follow_up(channels: Channels) -> BaseTool:
    async def follow_up(
            name: Annotated[str, Field(description="the name of the work, as it stands in the list")],
            message: Annotated[str, Field(description=(
                "what the person said to it, in their words; whole in itself, for it is read in that chat"))],
            kind: Annotated[Literal["change", "question"], Field(description=(
                "change: the work is to be done differently (leave Hill out); question: something more is asked (and "
                "how does Hill compare?)"))],
            runtime: Runtime,
    ) -> Shown:
        """Say something to work you gave to an agent before: it goes on in the same chat and still has all it read.
        For a further question on the same subject, a comparison with it, or a change to it, also when the work has
        ended. Another subject, or the same one afresh (again for today), gets a new chat instead; what one look
        answers, answer yourself. Decide it without asking the person."""
        ctx = current(runtime)
        try:
            threads = channels.at_work()
            if opened_by_agent(ctx):
                raise ChannelError("this chat was opened by an agent: it can't direct others", fix="do the work here")
            work = one_of(name, seen_from(ctx, await channels.work(ctx.principal)),
                        fix="For something new open a new chat")
            if work.state == "waiting":
                return refused(f"Nothing was sent: “{work.title}” waits for the person's answer in its own chat. "
                               "Say so.")
            text, addresses = given_along(ctx, messages_of(runtime), message.strip())
            if not text:
                raise ChannelError("the message names figures that are not the person's",
                                   fix="write it without them: they are read anew there")
            said = "\n".join(person_words(ctx, messages_of(runtime)))[-SAID_CHARS:]
            await (await channels.store()).said(work.placed.thread, said, *addresses)
            if kind == "change" and work.state == "working" and await threads.steer(work, text):
                return (f"“{work.title}” is told while it works. If it ends before it reads this, it is asked there "
                        "next.", {})
            await threads.then(ctx.principal, work, text,
                               id=uuid.uuid5(uuid.NAMESPACE_OID, f"{ctx.run_id}/{runtime.tool_call_id}").hex[:12])
            tells = "The person is told when it is answered." if await channels.tells(ctx) else \
                "Nobody tells the person when it is answered: say that they find it in that chat."
        except KeystoneError as exc:
            return refused(f"Not sent: {exc.advice}")
        when = "once it has ended what it is at" if work.going else "now"
        return f"“{work.title}” works on it {when}, in its own chat. {tells}", {}

    return own_tool(follow_up, holds=True, needs_person=True, does="starts")


def _change_work(channels: Channels) -> BaseTool:
    async def change_work(
            changes: Annotated[list[Asked], Field(min_length=1, description="all that the person wants changed")],
            runtime: Runtime,
    ) -> Shown:
        """Stop, resume, change or delete work in chats of its own and jobs that run by themselves: "stop that", "make
        it nine o'clock". The person is asked before something is changed or deleted; you need not ask them."""
        ctx = current(runtime)
        try:
            if opened_by_agent(ctx):
                raise ChannelError("this chat was opened by an agent: it can't direct others", fix="do the work here")
            steps = await _Changing(channels, ctx).read(changes)
            done = [await step.do() for step in steps if step.asks is None]
            if ask := [step for step in steps if step.asks is not None]:
                yes, answer = agreed(ctx, " ".join(str(step.asks) for step in ask), YES_SAID, NO_SAID, themselves=True)
                if not yes:
                    said = f"Nothing was changed or deleted. {without_yes(answer, NO_SAID)}"
                    return (f"{' '.join(done)} {said}", {}) if done else refused(said)
                done += [await step.do() for step in ask]
        except KeystoneError as exc:
            return refused(f"Not done: {exc.advice}")
        return " ".join(done), {}

    return own_tool(change_work, holds=True, needs_person=True, does="changes")


class _Step:
    def __init__(self, do: Callable[[], Any], said: str, asks: str | None = None) -> None:
        self._do, self.said, self.asks = do, said, asks

    async def do(self) -> str:
        await self._do()
        return self.said


class _Changing:
    """One call of `change_work`: every change is read before the first is made."""

    def __init__(self, channels: Channels, ctx: RunContext) -> None:
        self.channels, self.ctx, self.person = channels, ctx, ctx.principal
        self.standing: Any = channels.keystone.services.get("standing")

    async def read(self, changes: Sequence[Asked]) -> list[_Step]:
        works = seen_from(self.ctx, await self.channels.work(self.person))
        jobs = await self.standing.every(self.person) if self.standing is not None else []
        return [self._step(asked, works, jobs) for asked in changes]

    def _step(self, asked: Asked, works: Sequence[Work], jobs: Sequence[Any]) -> _Step:
        fits: dict[Change, Callable[[Any], bool]] = {
            "stop": lambda t: t.state in ("queued", "working", "waiting", "on"),
            "resume": lambda t: t.state in ("cancelled", "failed", "paused"),
            "change": lambda t: not isinstance(t, Work), "delete": lambda t: True}
        there = [*works, *jobs]
        found = one_of(asked.name, there, first=[t for t in there if fits[asked.change](t)])
        return self._work(asked, found) if isinstance(found, Work) else self._job(asked, found)

    def _work(self, asked: Asked, work: Work) -> _Step:
        threads, name = self.channels.at_work(), work.title
        if asked.change == "delete":
            return _Step(lambda: threads.delete(self.person, work), f"“{name}” is deleted.",
                         self.ctx.display.say(TO_DELETE, name=name))
        if asked.change == "change":
            raise ChannelError(f"“{name}” is work, and no job with a time",
                               fix="tell it with follow_up what is to be different")
        if asked.change == "stop":
            over = work.state in ("finished", "failed", "over")
            return _Step(lambda: threads.stop(work), f"“{name}” {'had ended already' if over else 'is stopped'}.")
        if work.going:
            return _Step(_nothing, f"“{name}” is being worked on already.")
        if work.state == "waiting":
            raise ChannelError(f"“{name}” waits for the person's answer in its own chat", fix="say so")
        key = f"{self.ctx.run_id} {work.id}"
        return _Step(lambda: threads.then(self.person, work, self.ctx.display.say(GO_ON),
                                          id=uuid.uuid5(uuid.NAMESPACE_OID, key).hex[:12]), f"“{name}” goes on.")

    def _job(self, asked: Asked, job: Any) -> _Step:
        standing, person, name = self.standing, self.person, job.name
        if asked.change == "stop" and job.state == "proposed":
            return _Step(_nothing, f"“{name}” does not run yet: it waits for the person's yes.")
        if asked.change == "stop":
            until = self._until(asked.until) if asked.until else None
            said = f" until {weekday_and_day(until, self.ctx.display)}: it goes on by itself then" if until else ""
            return _Step(lambda: standing.pause(person, job.id, until=until), f"“{name}” is paused{said}.")
        if asked.change == "resume":
            return _Step(lambda: standing.resume(person, job.id), f"“{name}” runs again: {standing.words(job)}.")
        if asked.change == "delete":
            return _Step(lambda: standing.remove(person, job.id), f"“{name}” is deleted.",
                         self.ctx.display.say(TO_DELETE, name=name))
        changes, how = self._changes(asked, job)
        return _Step(lambda: standing.edit(person, job.id, changes), f"“{name}” is changed: {how}.",
                     self.ctx.display.say(TO_CHANGE, name=name, how=how))

    def _until(self, words: str) -> datetime:
        zone = ZoneInfo(self.ctx.principal.timezone or calendar_of(self.ctx.pack).timezone)
        today = utcnow().astimezone(zone).date()
        if (day := day_of(words, today, calendar_of(self.ctx.pack))) <= today:
            raise ChannelError(f"{day.isoformat()} is not to come", fix="give a later day")
        return datetime(day.year, day.month, day.day, tzinfo=zone)

    def _changes(self, asked: Asked, job: Any) -> tuple[dict[str, Any], str]:
        """What `Standing.edit` is to change, and the same as the person reads it."""
        changes: dict[str, Any] = {"depth": asked.depth} if asked.depth else {}
        how = [self.ctx.display.say(DEPTH_SAID, depth=asked.depth)] if asked.depth else []
        if asked.at:
            schedule = job.trigger.get("schedule")
            if wrong := [t for t in asked.at if not HOUR.fullmatch(t.strip())]:
                raise ChannelError(f"'{wrong[0]}' is no time of day", fix="write it as 09:00")
            if not schedule or schedule.get("every") == "minutes":
                raise ChannelError(f"“{job.name}” does not run at a time of day")
            times = [t.strip().zfill(5) for t in asked.at]
            changes["trigger"] = {**job.trigger, "schedule": {**schedule, "at": times}}
            how.insert(0, self.ctx.display.say(AT, times=", ".join(times)))
        if asked.new_name and asked.new_name.strip():
            changes["name"] = asked.new_name.strip()
            how.append(f"“{changes['name']}”")
        if not changes:
            raise ChannelError("say in `at`, `depth` or `new_name` what is to change", fix=(
                "for another task propose a new job and delete this one"))
        return changes, ", ".join(how)


async def _nothing() -> None:
    pass
