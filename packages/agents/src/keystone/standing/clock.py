"""The clock of standing agents: takes what is due, looks at its triggers, works on the runs they start, and decides
whether a person is told. Several servers with one database share the work: what one took no other does, and what a
server that is gone had taken is taken again."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
from functools import partial
from itertools import takewhile
from typing import Any

from keystone.agents.unattended import NOTHING_TO_TELL
from keystone.core.errors import KeystoneError, described
from keystone.core.pack import calendar_of
from keystone.core.principal import Principal
from keystone.core.standing import News, Pause, StandingAgent, StandingError, StandingRun
from keystone.core.words import phrase
from keystone.standing.book import Standing, new_run
from keystone.standing.comparing import baseline, is_new, moved, read_figures
from keystone.standing.needs import missing
from keystone.standing.reading import SignedOutError, person_for
from keystone.standing.repeating import REPEATED, may_not_hold, script_of
from keystone.standing.running import Ended, Runner, RunsHere
from keystone.standing.updates import UpdatesTrigger
from keystone.storage import Change, StorageError
from keystone.storage.standing import CLOCK
from keystone.verify.middleware import EMPTY

log = logging.getLogger("keystone.standing")

LOOKS_AT_ONCE = 4
LOOK_AGAIN = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=10))
"""When a look that failed is made again, by how often it has: what it watches is mostly back soon. After these it
looks as often as its trigger does, and every ten minutes at the most."""
WAITS_FOR_PERSON = timedelta(hours=1)
"""How often it is asked whether a person who was signed out is back."""
BETWEEN_TRIES = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=20))
BEAT_S = 5.0
ENDS_WITHIN = timedelta(minutes=5)
"""How long the end of an answered run may take to be noted before another server tries the run anew."""
LONGEST_TEXT = 20_000
LOOKS_AGAIN, MOST_LOOKS = timedelta(minutes=15), 4
"""When what a run needs is missing and it is to try again: how long it waits, and how often it looks in all."""
LOOKED_THROUGH = 500
"""Pieces of news looked at for those that nobody read."""
LOOK_FAILED = phrase("It could not look at what it watches, {times} times in a row: {why}")
WAITS_SIGNED_OUT = phrase("It waits: you are signed out. Sign in, and it goes on by itself.")
WAITS_FOR_ANSWER = phrase("It waits for your answer in its chat.")
MISSING = phrase("It did not work, for something it needs is missing: {why}")
NOT_ANSWERED = phrase("nobody answered what it asked within {hours} hours")
UNREAD = phrase("It stopped: you have not looked at the last {times} things it told you. Resume it if you still want "
                "them.")
STOPPED, FAILED = phrase("It stopped: {why}."), phrase("It could not do its work: {why}.")
SIGNED_OUT, NO_ANSWER = phrase("you are signed out"), phrase("it gave no answer")
NOT_ITSELF = phrase("the agent '{agent}' doesn't work by itself here any more")
NOT_ALLOWED = phrase("you may not use its agent any more")
TOO_LONG = phrase("it took longer than {minutes} minutes")


class _Changed(Exception):
    """Its person changed it during a look, or another server ended the run: what was found is of no use."""


class Clock:
    def __init__(self, standing: Standing, runner: Runner | None = None) -> None:
        self.standing = standing
        self.runner: Runner = runner or RunsHere(standing)
        self.say = standing.keystone.display.say
        self.working: dict[str, asyncio.Task[None]] = {}
        """The runs this server works on."""
        self._beating: asyncio.Task[None] | None = None
        self._tidied: datetime | None = None
        self._looks = asyncio.Semaphore(LOOKS_AT_ONCE)

    async def watch(self) -> None:
        """Look at the clock again and again, until cancelled; what is being worked on is left to others then."""
        if not self.standing.keystone.features.standing:
            return
        try:
            while True:
                try:
                    await self.tick()
                except StorageError as exc:
                    log.warning("standing agents could not be looked after: %s", exc)
                except Exception:
                    log.exception("looking after the standing agents failed")
                with suppress(TimeoutError):
                    async with asyncio.timeout(self.standing.config.look_seconds):
                        await self.standing.woken.wait()
                self.standing.woken.clear()
        finally:
            await self.stop()

    async def tick(self) -> None:
        """Look at what is due, and start the runs there is room for."""
        store, now = await self.standing.store(), self.standing.now()
        while due := await store.take_due(now):
            await asyncio.gather(*(self._look(agent) for agent in due))
        await self._start()
        if self._tidied is None or now - self._tidied > timedelta(hours=1):
            self._tidied = now
            await store.tidy(now - timedelta(days=self.standing.config.keep_days))

    async def settle(self) -> None:
        """Wait until the runs begun here have ended."""
        while self.working:
            await asyncio.wait(self.working.values())  # `gather` would not let one just done be taken out

    async def stop(self) -> None:
        """This server stops: another one goes on with its runs, or this one when it is back."""
        going = list(self.working.values())
        for task in going:
            task.cancel()
        if self._beating is not None:
            self._beating.cancel()
        await asyncio.gather(*going, return_exceptions=True)
        await (await self.standing.store()).release()

    async def _start(self) -> None:
        store = await self.standing.store()
        while claimed := await store.claim(self.standing.now(), most=self.standing.config.max_running,
                                           mine=list(self.working)):
            run, again = claimed
            task = self.working[run.id] = asyncio.create_task(self._work(run, again=again))
            task.add_done_callback(partial(self._over, run.id))
        if self.working and (self._beating is None or self._beating.done()):
            self._beating = asyncio.create_task(self._beat())

    def _over(self, run: str, task: asyncio.Task[None]) -> None:
        """One whose end could not be noted is claimed again later."""
        self.working.pop(run, None)
        if not task.cancelled() and (failed := task.exception()) is not None:
            log.error("how run %s went could not be noted", run, exc_info=failed)

    async def _beat(self) -> None:
        """Say that this server still works on its runs, while it does."""
        while self.working:
            await asyncio.sleep(BEAT_S)
            try:
                await (await self.standing.store()).beat(list(self.working))
            except StorageError as exc:
                log.warning("the runs of standing agents could not be claimed anew: %s", exc)

    # looks

    async def _look(self, agent: StandingAgent) -> None:
        """Look at one trigger, and note what it saw and the run it starts in one step."""
        async with self._looks:
            now = self.standing.now()
            try:
                seen = await self.standing.look(agent, self.standing.rules.person)
            except SignedOutError:
                await self._note(agent, lambda a, _: self._signed_out(a, self._later(a, now, WAITS_FOR_PERSON)))
                return
            except Exception as exc:
                log.warning("standing agent %s could not be looked at: %s", agent.id, exc)
                said = exc.message if isinstance(exc, StandingError) else described(exc)
                await self._note(agent, lambda a, _: self._failed_look(a, said, self._look_again(a, now)))
                return

            again_at = seen.next_at and max(seen.next_at, now + timedelta(seconds=1))

            def rule(current: StandingAgent, _: StandingRun | None) -> Change:
                run = new_run(current, seen.fired, now) if seen.fired is not None else None
                news = [self._news(current, "trouble", seen.left_out)] if seen.left_out else []
                return Change(current.model_copy(update={
                    "watch": seen.seen, "next_at": again_at, "due_at": None,
                    "state": "on" if self._goes_on(current, again_at) else "done",
                    "paused": None, "failures": current.failures if seen.fired else 0,
                    "trouble": current.trouble if seen.fired else None}), run, news)

            await self._note(agent, rule)

    async def _note(self, looked_at: StandingAgent, rule: Any) -> None:
        def unless_changed(agent: StandingAgent, run: StandingRun | None) -> Change:
            if agent.next_at != looked_at.next_at or run is not None:
                raise _Changed
            done: Change = rule(agent, run)
            return done

        try:
            await self._change(looked_at, unless_changed)
        except _Changed:
            log.info("standing agent %s was changed during a look", looked_at.id)

    def _goes_on(self, agent: StandingAgent, again_at: datetime | None) -> bool:
        """Whether it has something to come: a next look, or something that wakes it."""
        kind = self.standing.kinds.get(agent.kind)
        return again_at is not None or (kind is not None and kind.waits)

    def _look_again(self, agent: StandingAgent, now: datetime) -> datetime:
        if agent.failures < len(LOOK_AGAIN):
            return now + LOOK_AGAIN[agent.failures]
        return self._later(agent, now, LOOK_AGAIN[-1])

    def _later(self, agent: StandingAgent, now: datetime, otherwise: timedelta) -> datetime:
        """When its trigger looks next, or, where that says nothing, after `otherwise`."""
        try:
            every = self.standing.trigger(agent).every()
        except StandingError:
            every = None
        if every is None:
            return now + otherwise
        return max(now + LOOK_AGAIN[-1], calendar_of(self.standing.keystone.pack).next(every, now))

    def _failed_look(self, agent: StandingAgent, said: str, again_at: datetime) -> Change:
        failures = agent.failures + 1
        news = [self._news(agent, "trouble", self.say(LOOK_FAILED, times=failures, why=said))
                ] if failures == self.standing.config.tell_failures_after else []
        return Change(agent.model_copy(update={"failures": failures, "trouble": said, "next_at": again_at}), None, news)

    def _signed_out(self, agent: StandingAgent, again_at: datetime | None, run: StandingRun | None = None) -> Change:
        """It waits for its person, and says so once."""
        told = agent.paused is not None and agent.paused.why == "signed_out"
        news = [] if told else [self._news(agent, "paused", self.say(WAITS_SIGNED_OUT))]
        pause = agent.paused if told else Pause(why="signed_out", words=self.say(SIGNED_OUT), at=self.standing.now())
        return Change(agent.model_copy(update={"state": "paused", "paused": pause, "next_at": again_at}), run, news)

    # runs

    async def _work(self, run: StandingRun, *, again: bool) -> None:
        store = await self.standing.store()
        agent = await store.get(run.agent)
        if agent is None:
            return
        if run.asked_at is not None:
            await self._not_answered(agent, run)
            return
        try:
            person = await person_for(agent, self.standing.rules.person)
        except SignedOutError:
            waits = run.model_copy(update={"ready_at": self.standing.now() + WAITS_FOR_PERSON, "started_at": None,
                                           "tries": run.tries - 1})
            await self._change_run(agent, run, lambda a: self._signed_out(a, a.next_at, waits))
            return
        if not_now := self._may_not(agent, person):
            await self._change_run(agent, run, lambda a: self._stopped(a, run, not_now))
            return
        if absent := await missing(agent.needs, self.standing.checks, person):
            said = self.say(MISSING, why="; ".join(absent))
            await self._change_run(agent, run, lambda a: self._without(a, run, said))
            return
        try:
            async with asyncio.timeout(self.standing.config.run_minutes * 60):
                ended = await self.runner.work(run, agent, person, again=again)
        except TimeoutError:
            ended = Ended("failed", error=self.say(TOO_LONG, minutes=f"{self.standing.config.run_minutes:g}"))
        except Exception as exc:
            log.exception("a run of standing agent %s failed", agent.id)
            ended = Ended("failed", error=described(exc))
        if ended is not None:
            await self._end(agent, run, ended)
            await self._start()

    async def answered(self, agent: StandingAgent, run: StandingRun, ended: Ended | None) -> None:
        """Its person answered what a run asked, and it went on in its chat. `ended`: how that ended; None when it asked
        them again."""
        now, wait = self.standing.now(), timedelta(hours=self.standing.config.answer_hours)

        def rule(current: StandingAgent, there: StandingRun | None) -> Change:
            if there is None or there.id != run.id or there.asked_at is None:
                raise _Changed
            if ended is None:
                return Change(current, there.model_copy(update={"asked_at": now, "ready_at": now + wait}))
            return Change(current, there.model_copy(update={"asked_at": None, "ready_at": now + ENDS_WITHIN}))

        with suppress(_Changed):
            change = await (await self.standing.store()).change(agent.id, rule)
            if change is not None and change.run is not None and ended is not None:
                await self._end(change.agent, change.run, ended)

    async def _not_answered(self, agent: StandingAgent, run: StandingRun) -> None:
        """It waited long enough: its next run comes as planned. What it asked still stands in its chat."""
        why = self.say(NOT_ANSWERED, hours=f"{self.standing.config.answer_hours:g}")

        def rule(current: StandingAgent, there: StandingRun | None) -> Change:
            if there is None or there.id != run.id or there.asked_at is None:
                raise _Changed
            return Change(current, there.model_copy(update={
                "tries": run.tries - 1, "ended_at": self.standing.now(), "outcome": "waiting", "error": why}))

        with suppress(_Changed):
            await self._change(agent, rule)

    def _may_not(self, agent: StandingAgent, person: Principal) -> Pause | None:
        if agent.entry not in self.standing.entries():
            return Pause(why="gone", words=self.say(NOT_ITSELF, agent=agent.entry))
        if not self.standing.rules.may(person, agent.entry):
            return Pause(why="not_allowed", words=self.say(NOT_ALLOWED))
        return None

    def _without(self, agent: StandingAgent, run: StandingRun, said: str) -> Change:
        """What it needs is not there: it doesn't work, and its person is told once, however long that lasts."""
        now, looked = self.standing.now(), run.looked + 1
        if agent.if_missing == "retry" and looked < MOST_LOOKS:
            return Change(agent, run.model_copy(update={
                "looked": looked, "ready_at": now + LOOKS_AGAIN, "started_at": None, "tries": run.tries - 1,
                "error": said}))
        tell = agent.if_missing != "skip" and agent.trouble != said
        run = run.model_copy(update={"looked": looked, "ended_at": now, "outcome": "cancelled", "error": said})
        return Change(agent.model_copy(update={"trouble": said, "updated_at": now}), run,
                      [self._news(agent, "trouble", said, run)] if tell else [])

    def _stopped(self, agent: StandingAgent, run: StandingRun, pause: Pause) -> Change:
        now = self.standing.now()
        return Change(agent.model_copy(update={"state": "paused", "paused": pause.model_copy(update={"at": now}),
                                               "next_at": None}),
                      run.model_copy(update={"ended_at": now, "outcome": "cancelled", "error": pause.words}),
                      [self._news(agent, "paused", self.say(STOPPED, why=pause.words))])

    async def _end(self, agent: StandingAgent, run: StandingRun, ended: Ended) -> None:
        now, config = self.standing.now(), self.standing.config
        if ended.outcome == "finished" and (not str(ended.final.get("text") or "").strip() or any(
                flag.startswith(f"{EMPTY}:") for flag in ended.final.get("flags") or [])):
            ended = Ended("failed", error=self.say(NO_ANSWER))
        if ended.outcome == "failed" and run.tries < config.tries:
            pause = BETWEEN_TRIES[min(run.tries, len(BETWEEN_TRIES)) - 1]
            again = run.model_copy(update={"ready_at": now + pause, "started_at": None, "error": ended.error})
            given_up = run.model_copy(update={"ended_at": now, "outcome": "failed", "error": ended.error})
            await self._change_run(agent, run, lambda a: Change(a, given_up if a.state == "paused" and not (
                a.paused is not None and a.paused.why == "signed_out") else again))
            return
        tried, run = run, run.model_copy(update={"ended_at": now, "outcome": ended.outcome, "error": ended.error})
        if ended.outcome == "finished":
            done = await self._judged(agent, run, ended)
        elif ended.outcome == "failed":
            done = self._failed(agent, run)
        else:
            asks = [self._news(agent, "question", self.say(WAITS_FOR_ANSWER), run)]
            done = Change(agent, run, asks if ended.outcome == "waiting" else [])
            if ended.outcome == "waiting" and agent.asks:
                done = Change(agent, tried.model_copy(update={
                    "asked_at": now, "ready_at": now + timedelta(hours=config.answer_hours)}), asks)

        def rule(current: StandingAgent) -> Change:
            return Change(current.model_copy(update={
                "last_run_at": now, "updated_at": now,
                **{k: getattr(done.agent, k) for k in ("figures", "failures", "trouble")},
                **self._learned(current, done.agent),
                **({"state": "on" if self._goes_on(current, current.next_at) else "done", "paused": None}
                   if current.paused is not None and current.paused.why == "signed_out" else {})}), done.run, done.news)

        await self._change_run(agent, tried, rule)
        if done.news and run.cause.kind in (CLOCK, UpdatesTrigger.kind):
            await self._pause_unread(agent)

    async def _pause_unread(self, agent: StandingAgent) -> None:
        """Work that nobody reads costs, and hides what matters: it stops, and says so."""
        most = self.standing.config.pause_unread
        if most is None or agent.keep:
            return
        last = await (await self.standing.store()).told(agent.id, limit=max(most, LOOKED_THROUGH))
        told = list(takewhile(lambda n: n.seen_at is None, last))
        since = self.standing.now() - timedelta(days=self.standing.config.unread_days)
        if len(told) < most or told[-1].at > since:
            return
        said, now = self.say(UNREAD, times=len(told)), self.standing.now()

        def rule(current: StandingAgent, _: StandingRun | None) -> Change:
            if current.state != "on" or current.keep:
                return Change(current)
            return Change(current.model_copy(update={"state": "paused", "next_at": None, "updated_at": now,
                                                     "paused": Pause(why="unread", words=said, at=now)}),
                          None, [self._news(current, "paused", said)])

        await self._change(agent, rule)

    async def _change_run(self, agent: StandingAgent, run: StandingRun, rule: Callable[[StandingAgent], Change]
                          ) -> None:
        """Note how this try of a run went, unless another server has done so."""

        def unless_noted(current: StandingAgent, there: StandingRun | None) -> Change:
            if there is None or not there.working or there.run_id != run.run_id:
                raise _Changed
            return rule(current)

        try:
            await self._change(agent, unless_noted)
        except _Changed:
            log.warning("run %s was somebody else's by then", run.run_id)

    def _failed(self, agent: StandingAgent, run: StandingRun) -> Change:
        """What was to happen now and did not is always told; a scheduled run comes again, so it is told when it goes
        on failing. The words are the code's, for there is no answer."""
        failures = agent.failures + 1
        tell = run.cause.kind != "schedule" or failures == self.standing.config.tell_failures_after
        why = f"{run.cause.words} " if run.cause.kind not in ("schedule", "now") else ""
        news = [self._news(agent, "trouble", why + self.say(FAILED, why=run.error), run)] if tell else []
        return Change(agent.model_copy(update={"failures": failures, "trouble": run.error}), run, news)

    async def _judged(self, agent: StandingAgent, run: StandingRun, ended: Ended) -> Change:
        """Whether a run that ended with an answer is worth telling: what was asked for or fired is, and so is what
        moved, what was not there before, and what was made."""
        final, ctx = ended.final, ended.ctx
        text = str(final["text"])[:LONGEST_TEXT]
        cited, data = list(final.get("figures") or {}), final.get("data") or {}
        now = await asyncio.to_thread(read_figures, ctx, cited) if ctx is not None else {}
        display, by = self.standing.keystone.display, self.standing.config.moved_by
        changes = moved(agent.figures, now, display, by=by)
        first = agent.last_run_at is None
        new = await asyncio.to_thread(is_new, ctx, agent.figures, now, cited) if ctx is not None and not first else []
        why = [word for word, so in (
            ("fired", run.cause.kind not in ("schedule", "now")), ("asked", run.cause.kind == "now" or ended.answered),
            ("always", agent.tell == "always"), ("first", first), ("moved", bool(changes)),
            ("new", bool(new)), ("drafted", bool(data.get("requests") or data.get("drafts"))),
            ("made", bool(data.get("artifacts"))),
            ("nothing to compare", not now)) if so]
        if agent.not_wanted and text.strip().rstrip(".") == NOTHING_TO_TELL.rstrip(".") and "asked" not in why:
            why, changes = [], []
        run = run.model_copy(update={"text": text, "moved": changes, "told": bool(why), "why": why or ["same"],
                                     "by": "code" if final.get(REPEATED) else "agent"})
        if agent.repeat and not final.get(REPEATED):
            agent = await self._to_repeat(agent, ended)
        news = [self._news(agent, "news", text, run)] if why and not ended.seen else []
        return Change(agent.model_copy(update={"figures": baseline(agent.figures, now, told=bool(why)), "failures": 0,
                                               "trouble": None}), run, news)

    async def _to_repeat(self, agent: StandingAgent, ended: Ended) -> StandingAgent:
        """The agent with its new answer to be repeated from now on, or with why that can't be."""
        if ended.ctx is None:
            return agent
        keystone = self.standing.keystone
        try:
            script = await asyncio.to_thread(script_of, ended.ctx, ended.final, agent.goal, keystone.builder,
                                             agent.entry)
            why = await may_not_hold(script, keystone.models, keystone.agents[agent.entry].model, person=agent.owner)
        except KeystoneError as exc:
            why = exc.message
        except Exception:
            log.exception("the answer of standing agent %s could not be kept", agent.id)
            why = "it could not be kept to be given again; the server's log says why"
        if why is not None:
            return agent.model_copy(update={"script": None, "not_repeated": why})
        return agent.model_copy(update={"script": script.model_dump(mode="json")})

    @staticmethod
    def _learned(current: StandingAgent, done: StandingAgent) -> dict[str, Any]:
        """What the run says of repeating it, unless its person asked for something else meanwhile."""
        if not current.repeat or current.goal != done.goal or (done.script is None and done.not_repeated is None):
            return {}
        return {"script": done.script, "not_repeated": done.not_repeated if done.script is None
                else current.not_repeated}

    # telling

    def _news(self, agent: StandingAgent, kind: Any, text: str, run: StandingRun | None = None) -> News:
        about = {"run": run.id, "run_id": run.run_id, "chat": agent.chat, "moved": run.moved, "why": run.why
                 } if run is not None else {}
        return News(id=uuid.uuid4().hex[:16], owner=agent.owner, agent=agent.id, name=agent.name, kind=kind, text=text,
                    at=self.standing.now(), **about)

    async def _change(self, agent: StandingAgent, rule: Any) -> None:
        change = await (await self.standing.store()).change(agent.id, rule)
        if change is not None and change.news:
            await self.standing.tell(change.news, change.agent)


