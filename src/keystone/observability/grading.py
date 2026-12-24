"""Judges at work: a share of the finished runs graded, away from the runs themselves. Which runs is settled by a hash
of the run, so asking again gives the same ones, and each rule has a share of its own. Several processes may grade from
one database: an answer is given to one of them at a time."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from keystone.core.answers import AnswerRecord, Score
from keystone.core.errors import ConfigError
from keystone.core.hashing import share_of
from keystone.judges import Case, Judge, judge_of
from keystone.observability.answers import Answers
from keystone.observability.config import JudgesConfig
from keystone.observability.work import OK

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.observability.watching import Watch

log = logging.getLogger("keystone.observability")
EARLIER = 5
"""Questions before this one that a judge is shown."""


def judges_of(keystone: Keystone, config: JudgesConfig) -> dict[str, Judge]:
    """The judges of `rules`, by the name of their score."""
    named: dict[str, Judge] = {}
    for rule in config.rules:
        judge = judge_of(rule, keystone.models, model=config.model, root=keystone.builder.root)
        if judge.name in named:
            raise ConfigError(f"two judges give the score '{judge.name}'", fix="give each a name of its own")
        named[judge.name] = judge
    return named


class Grading:
    def __init__(self, keystone: Keystone, config: JudgesConfig, answers: Answers) -> None:
        self.keystone = keystone
        self.config = config
        self.answers = answers
        self.judges = judges_of(keystone, config)

    def due(self, answer: AnswerRecord) -> list[str]:
        """The rules that take this one. An incognito chat is nobody's to read."""
        if not self.keystone.features.judges or answer.incognito or answer.outcome != OK or not answer.text:
            return []
        return [name for name, judge in self.judges.items() if share_of(name, answer.run_id) < self._share(judge)]

    def _share(self, judge: Judge) -> float:
        own = getattr(getattr(judge, "rubric", None), "sample", None)
        return self.config.sample if own is None else float(own)

    async def once(self, watch: Watch | None = None) -> int:
        """Grade what is due now, `at_once` at a time; how many grades were given. `watch`: counts the judges' own
        model calls."""
        if watch is not None:
            watch.count_beside("judge")
        store, given = await self.answers.store(), 0
        while taken := await store.take_due(self.config.at_once):
            given += sum(await asyncio.gather(*map(self._grade, taken)))
        return given

    async def _grade(self, answer: AnswerRecord) -> int:
        store = await self.answers.store()
        earlier = [(a.question, a.text) for a in await store.of_chat(answer.thread) if a.created_at < answer.created_at]
        case = Case(question=answer.question, answer=answer.text, evidence=answer.evidence, scope=self._scope(answer),
                    earlier=earlier[-EARLIER:])
        given, left = 0, list(answer.due)
        for name in answer.due:
            if name in self.judges:
                try:
                    given += await self._score(answer, self.judges[name], case)
                except Exception as exc:
                    log.warning("the judge %s failed on run %s (%s): asked again later", name, answer.run_id,
                                type(exc).__name__)
                    continue
            left.remove(name)
        await store.graded(answer.run_id, left)
        return given

    async def _score(self, answer: AnswerRecord, judge: Judge, case: Case) -> int:
        grade = await judge.grade(case)
        if grade.verdict == "cannot_tell":
            log.info("the judge %s could not tell for run %s", judge.name, answer.run_id)
            return 0
        met = grade.verdict == "met"
        await self.answers.score(answer, Score(run_id=answer.run_id, name=judge.name, value=float(met), good=met,
                                               comment=grade.why, source="judge", by=judge.fingerprint()))
        return 1

    def _scope(self, answer: AnswerRecord) -> str:
        """What the agent says it is there for, with its team."""
        agents = self.keystone.agents
        if (lead := agents.get(answer.agent)) is None:
            return ""
        members = [agents[m.name] for m in getattr(lead, "member_refs", list)() if m.name in agents]
        return "\n".join([lead.description, *(f"- {m.name}: {m.description}" for m in members)]).strip()
