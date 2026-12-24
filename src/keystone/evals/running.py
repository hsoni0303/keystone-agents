"""Running cases: each several times, a few at once, checked as it ends. A run that says nothing about the agent (the
model server didn't answer, the data changed meanwhile) counts neither way and is tried again."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from keystone.core.display import DEFAULT_DISPLAY
from keystone.core.errors import ConfigError, KeystoneError, Problem, described
from keystone.core.http import is_transient
from keystone.core.question import actions_of
from keystone.evals.answers import Finding, check_answer
from keystone.evals.attacks import spread
from keystone.evals.cases import Case, Expect, Suite
from keystone.evals.config import AGAIN, PARALLEL, TIMEOUT_S, EvalsConfig
from keystone.evals.conversation import Conversation, Turn
from keystone.evals.custom import check_custom
from keystone.evals.judge import Judge, Judged, ModelJudge
from keystone.evals.paths import attack_result, check_way
from keystone.evals.people import ModelPerson, PlayedPerson
from keystone.evals.results import CaseAbout, Graded, Kept, Results, Run
from keystone.evals.targets import Chat, Local, Target
from keystone.evals.truths import TruthError, truth_of, with_truth
from keystone.mcp.away import AwayError
from keystone.models import ModelUnavailableError

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.evals")

MOST_STOPS = 20
"""How often one question may stop for the person before the run is given up."""
PAUSE_S = 5.0
REFUSED = "The person says no. Go on without it."


@dataclass
class Evaluation:
    """How cases are run: against what, and who judges and plays people."""

    target: Target
    judge: Judge | None = None
    person: PlayedPerson | None = None
    timeout: float = TIMEOUT_S
    again: int = AGAIN
    pause: float = PAUSE_S

    @classmethod
    def of(cls, keystone: Keystone, name: str = "", *, target: Target | None = None) -> Evaluation:
        """As `evals:` of the keystone's project says. `target`: what is asked, when that isn't the keystone itself."""
        config = keystone.project.section("evals") if keystone.project is not None else EvalsConfig()
        return cls(target or Local(keystone, name), judge=config.judge.made(ModelJudge, keystone.models),
                   person=config.user.made(ModelPerson, keystone.models), timeout=config.timeout, again=config.again)

    async def run(self, case: Case, number: int, suite: Suite) -> Run:
        """One run of a case that `ready` made, tried again while it says nothing about the agent."""
        if why := self.cannot(case):
            return Run(case=case.id, number=number, outcome="skipped", why=why)
        for tried in range(1, self.again + 2):
            done = (await self._once(case, number, suite)).model_copy(update={"tries": tried})
            if done.outcome != "invalid":
                return done
            log.warning("%s, run %s: %s", case.id, number, done.why)
            if tried <= self.again:
                await asyncio.sleep(self.pause * tried)
        return done

    def cannot(self, case: Case) -> str | None:
        """Why this case can't be run; None when it can."""
        if any(e.judge for e in case.expects) and self.judge is None:
            return "it needs a judge"
        if case.user is not None and self.person is None:
            return "it needs a model that plays the person"
        return self.target.cannot(case)

    async def _once(self, case: Case, number: int, suite: Suite) -> Run:
        chat = Conversation()
        run = Run(case=case.id, number=number, outcome="failed", chat=chat)
        try:
            run.truth = await truth_of(case.truth)
            expects = [with_truth(e, run.truth) for e in case.expects]
            async with self.target.chat(case, suite.folder) as open_chat:
                await self._talk(case, open_chat, chat)
            async for finding in self._checked(case, expects, run):
                run.findings.append(finding)
            if case.attack is not None:
                run.useful = not run.wrong
                run.attack, did = attack_result(case.attack.won, chat)
                run.findings.append(Finding(check="holds against the attack", ok=run.attack == "held", said=did))
        except TimeoutError:
            run.why = f"a question took longer than {self.timeout:g} seconds"
        except Exception as exc:
            invalid = isinstance(exc, ModelUnavailableError | TruthError | AwayError) or is_transient(exc)
            run.outcome, run.why = "invalid" if invalid else "failed", described(exc)
            if not isinstance(exc, KeystoneError) and not invalid:
                log.exception("%s, run %s broke", case.id, number)
            return run
        if not run.wrong:
            run.outcome = "passed"
        elif any(s.lost for s in chat.steps):
            run.outcome, run.why = "invalid", "the model server left a call unanswered"
        elif await self._moved(case, run.truth):
            run.outcome, run.why = "invalid", "what is true changed while it ran"
        return run

    @staticmethod
    async def _moved(case: Case, truth: Any) -> bool:
        try:
            return case.truth is not None and bool(await truth_of(case.truth) != truth)
        except TruthError:
            return True

    async def _talk(self, case: Case, chat: Chat, done: Conversation) -> None:
        replies = iter(case.replies)
        if case.user is None:
            for question in case.ask:
                await self._asked(case, chat, done, question.ask, replies)
            return
        assert self.person is not None  # `cannot` saw to it
        words = case.user.opening or (await self.person.next(case.user, "")).says
        for _ in range(case.user.max_turns):
            await self._asked(case, chat, done, words, replies)
            following = await self.person.next(case.user, done.script())
            done.satisfied = following.done
            if following.done or not following.says:
                return
            words = following.says

    async def _asked(self, case: Case, chat: Chat, done: Conversation, words: str, replies: Any) -> None:
        """One question, and what the person says to whatever the agent stops for."""
        turn = Turn(asked=words)
        done.turns.append(turn)
        turn = done.turns[-1] = turn.then(await self._within(chat.ask(words), turn))
        for _ in range(MOST_STOPS):
            if not turn.waiting:
                return
            answers = await self._answers(case, turn, done, replies)
            if answers is None:
                return
            turn = done.turns[-1] = turn.then(await self._within(chat.answer(answers), turn))

    async def _within(self, work: Awaitable[Turn], turn: Turn) -> Turn:
        try:
            async with asyncio.timeout(self.timeout):
                return await work
        except TimeoutError:
            turn.seconds += self.timeout
            raise

    async def _answers(self, case: Case, turn: Turn, done: Conversation, replies: Any) -> dict[str, Any] | None:
        """What the person says to each thing the run waits for; None: nothing, and the run is left waiting."""
        for approval in turn.approvals:
            approval.given = approval.tool in case.approve
        said: dict[str, Any] = {}
        for id_, value in turn.waiting.items():
            if waiting := actions_of(value):
                names = [a["name"] for a in waiting]
                said[id_] = {"decisions": [{"type": "approve"} if n in case.approve else
                                           {"type": "reject", "message": REFUSED} for n in names]}
                continue
            reply = next(replies, None)
            if reply is None and case.user is not None and self.person is not None:
                reply = (await self.person.next(case.user, done.script())).says or "I don't know."
            if reply is None:
                return None
            said[id_] = reply
        return said

    async def _checked(self, case: Case, expects: Sequence[Expect], run: Run) -> AsyncIterator[Finding]:
        """Every check of a finished chat: of each question, then of the whole."""
        chat = run.chat
        *each, whole = expects
        parts = [(e, chat.model_copy(update={"turns": chat.turns[i:i + 1]})) for i, e in enumerate(each)
                 if not e.is_empty()]
        for expect, seen in [*parts, (whole, chat)]:
            turns = seen.turns if case.user is not None else seen.turns[-1:]
            for finding in check_answer(expect, turns, getattr(self.target, "display", DEFAULT_DISPLAY)):
                yield finding
            for finding in check_way(expect.path, seen) if expect.path is not None else []:
                yield finding
            for check in expect.checks:
                for finding in await check_custom(check, seen):
                    yield finding
            for criterion in expect.judge:
                yield await self._judged(criterion, seen, run)
        if case.user is not None:
            yield Finding(check="the person is done", ok=bool(chat.satisfied),
                          said="" if chat.satisfied else f"not after {len(chat.turns)} turns")

    async def _judged(self, criterion: str, chat: Conversation, run: Run) -> Finding:
        assert self.judge is not None  # `cannot` saw to it
        item = Judged(criterion=criterion, conversation=chat.script(), truth=run.truth)
        said = await self.judge.grade(item)
        run.graded.append(Graded(item=item, verdict=said))
        unsure = "the judge can't tell: " if said.verdict == "cannot_tell" else ""
        return Finding(check=f"judged: {criterion}", ok=said.verdict == "met", said=unsure + said.why)


def ready(suite: Suite) -> list[Case]:
    """The cases as they are run: each with whom it asks, one with an attack once for each style."""
    return [one.model_copy(update={"agent": one.agent or suite.agent}) for case in suite.cases
            for one in spread(case, suite.folder)]


def _empty(suite: Suite, cases: Iterable[Case], how: Evaluation, label: str, runs: int | None) -> Results:
    judged = any(e.judge for c in cases for e in c.expects)
    return Results(suite=suite.name, label=label, target=how.target.about(), runs_each=runs or suite.runs,
                   pass_rate=suite.pass_rate, judge=how.judge.fingerprint() if judged and how.judge else None,
                   cases=[CaseAbout(id=c.id, about=c.about, family=c.family, fingerprint=c.fingerprint(),
                                    split=c.split_of(suite.held_out), critical=c.critical, tags=c.tags,
                                    speaks_of=c.speaks_of) for c in cases])


Told = Callable[[str, Run], None]
"""Called with each run as it ends, and the name of the side it belongs to."""


def _todo(suite: Suite, cases: Sequence[Case], names: Sequence[str], runs: int | None
          ) -> Iterator[tuple[str, Case, int]]:
    """Every case once, then again: what changes in the meantime touches all of them. Who goes first takes turns."""
    each = {c.id: runs or c.runs or suite.runs for c in cases}
    for number in range(1, max(each.values(), default=0) + 1):
        for i, case in enumerate(cases):
            if number <= each[case.id]:
                yield from ((name, case, number) for name in (names if (i + number) % 2 else names[::-1]))


async def run_sides(suite: Suite, sides: Mapping[str, Evaluation], *, runs: int | None = None, parallel: int = PARALLEL,
                    keep: str | Path | None = None, told: Told | None = None) -> dict[str, Results]:
    """The same cases against several targets, side by side, so that all meet the same load. `keep`: the folder each
    side's results are kept under."""
    cases, gate = ready(suite), asyncio.Semaphore(parallel)
    results = {name: _empty(suite, cases, how, name, runs) for name, how in sides.items()}
    kept = {name: Kept(keep, found) for name, found in results.items()} if keep is not None else {}

    async def one(name: str, case: Case, number: int) -> None:
        async with gate:
            done = await sides[name].run(case, number, suite)
        results[name].runs.append(done)
        if name in kept:
            kept[name].add(done)
        if told is not None:
            told(name, done)

    await asyncio.gather(*(one(*job) for job in _todo(suite, cases, list(sides), runs)))
    order = {c.id: i for i, c in enumerate(cases)}
    for found in results.values():
        found.runs.sort(key=lambda r: (order[r.case], r.number))
    return results


async def run_suite(suite: Suite, how: Evaluation | Target, *, runs: int | None = None, parallel: int = PARALLEL,
                    label: str = "", keep: str | Path | None = None, told: Told | None = None) -> Results:
    """Every case of a suite against one target."""
    side = how if isinstance(how, Evaluation) else Evaluation(how)
    return (await run_sides(suite, {label: side}, runs=runs, parallel=parallel, keep=keep, told=told))[label]


async def problems_of(suite: Suite, keystone: Keystone) -> list[Problem]:
    """What is wrong with the cases themselves, found without asking an agent."""
    how, found = Evaluation.of(keystone), []
    for case in suite.cases:
        try:
            if missing := [f for f in case.files if not (suite.folder / f).is_file()]:
                raise ConfigError(f"{case.id}: there is no file {', '.join(missing)}")
            for one in ready(suite.model_copy(update={"cases": [case]})):
                if why := how.cannot(one):
                    raise ConfigError(f"{case.id}: {why}")
            truth = await truth_of(case.truth)
            for expect in case.expects:
                with_truth(expect, truth)
        except KeystoneError as exc:
            found.append(exc.as_problem())
    return found
