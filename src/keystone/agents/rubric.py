"""A rubric (`answer.rubric`, `report.rubric`): what a good answer has, in plain words, checked before it goes out. For
each criterion another model reads the question, the answer and what the answer cites, never how the agent came to it.
What is not met goes back with the reason (`keystone.verify` does that as with any check)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from keystone.core.errors import ConfigError, Location, Problem
from keystone.core.fencing import without_hidden
from keystone.core.results import Results
from keystone.core.run import RunContext
from keystone.core.specparts import RubricSettings
from keystone.core.specs import AgentSpec
from keystone.core.views import as_evidence
from keystone.judges import Case, Grade, Judge, ModelJudge, criterion, judge_of
from keystone.models import ModelProvider
from keystone.verify import Draft, Grading, Issue

log = logging.getLogger("keystone.agents")

NAME = "rubric"
LONGEST_WHY = 400
EVIDENCE_CHARS = 24_000
CUT = "\n[cut here: the assistant saw more than this]"
EARLIER = 3
"""Questions before this one that a judge sees, so that it can read a follow-up."""


@dataclass(frozen=True)
class Grader:
    """Grades drafts of one agent."""

    models: ModelProvider
    settings: RubricSettings
    root: Path

    name = NAME

    @property
    def most(self) -> int:
        return self.settings.most

    async def __call__(self, draft: Draft, ctx: RunContext) -> Grading:
        """What is not met, and what could not be decided: for either the criterion and why."""
        before = [(str(turn.get("question") or ""), str(turn.get("text") or "")) for turn in draft.earlier[-EARLIER:]]
        case = Case(question=draft.question, answer=draft.text, evidence=evidence(draft, ctx.results), earlier=before)
        judges = [self._judge(rule, ctx.principal.user_id) for rule in self.settings.criteria]
        grades = await asyncio.gather(*(self._grade(said, judge, case) for said, judge in judges))
        found = Grading()
        for (said, _), grade in zip(judges, grades, strict=True):
            if grade.verdict == "not_met":
                why = str(without_hidden(grade.why)).strip()[:LONGEST_WHY]
                found.unmet.append(Issue(NAME, "", f'"{said}" is not met' + (f": {why}" if why else "")))
            elif grade.verdict == "cannot_tell":
                found.open.append(Issue(NAME, "", f'"{said}" could not be checked'))
        ctx.emit("rubric.graded", target=draft.target, round=draft.round, unmet=[i.message for i in found.unmet],
                 open=[i.message for i in found.open])
        return found

    def _judge(self, rule: object, person: str) -> tuple[str, Judge]:
        if not isinstance(rule, str):
            judge = judge_of(rule, self.models)  # type: ignore[arg-type]  # the spec holds text or an ImplSpec
            return judge.name, judge
        asked = criterion(rule, self.root)
        return heading(rule, self.root), ModelJudge(self.models, asked, self.settings.model, person=person)

    @staticmethod
    async def _grade(said: str, judge: Judge, case: Case) -> Grade:
        try:
            return await judge.grade(case)
        except Exception:
            log.warning("a criterion could not be graded (%s)", said, exc_info=True)
            return Grade(verdict="cannot_tell")


def heading(rule: str, root: Path) -> str:
    """The criterion in one line: a rubric in a file explains itself in more."""
    return criterion(rule, root).criterion.splitlines()[0].strip().rstrip(".")


def told_to(spec: AgentSpec, root: Path) -> list[str]:
    """The criteria an agent is told it will be graded by."""
    settings = spec.ending.rubric if spec.ending is not None else None
    return [heading(rule, root) for rule in settings.criteria if isinstance(rule, str)] if settings else []


def rubric_problems(agents: Mapping[str, AgentSpec], root: Path) -> list[Problem]:
    """Criteria that name a rubric which can't be read."""
    found = []
    for name, spec in agents.items():
        try:
            told_to(spec, root)
        except ConfigError as exc:
            found.append(Problem(code="agents.rubric", message=f"{name}: {exc.message}", fix=exc.fix,
                                 location=Location(path=f"agents.{name}")))
    return found


def evidence(draft: Draft, results: Results) -> str:
    """What the answer cites: the figures as they read in it, then the results they are from."""
    figures = "\n".join(f"{ref} = {reads}" for ref, reads in draft.figures.items())
    whole = "\n\n".join(filter(None, [figures, *(as_evidence(r) for r in draft.cited)]))
    return whole if len(whole) <= EVIDENCE_CHARS else whole[:EVIDENCE_CHARS] + CUT
