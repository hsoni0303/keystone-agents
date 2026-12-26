"""How an answer is judged: by a model with a rubric, or by a judge of your own."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field

from keystone.core.errors import ConfigError
from keystone.core.fencing import fence
from keystone.core.plugins import ImplSpec, build_impl
from keystone.judges.asking import Grade, judging, mark_of
from keystone.judges.rubrics import Rubric, rubric
from keystone.models import ModelProvider, reply

TASK = judging("You check one answer that an assistant gave to a person, against one criterion.")


class Case(BaseModel):
    """One answer to judge."""

    question: str
    answer: str
    evidence: str = ""
    """What the assistant read for it."""
    scope: str = ""
    """What the assistant is there for."""
    earlier: list[tuple[str, str]] = Field(default_factory=list)
    """The questions before in the same chat, with their answers."""


@runtime_checkable
class Judge(Protocol):
    """Your own: `{impl: pkg.mod:Judge}` in place of a rubric."""

    name: str
    """What its score is called."""

    async def grade(self, case: Case) -> Grade: ...

    def fingerprint(self) -> str:
        """The same for a judge that judges the same way: stands beside each of its grades."""
        ...


class ModelJudge:
    """A model that reads a rubric."""

    def __init__(self, models: ModelProvider, rubric: Rubric, model: str | None = None, task: str = TASK, *,
                 person: str | None = None) -> None:
        """`person`: who waits for the grade; without one its calls stand behind all those that people wait for."""
        self.models, self.rubric, self.model, self.task = models, rubric, model, task
        self.person = person
        self.name = rubric.name

    async def grade(self, case: Case) -> Grade:
        return await reply(self.models, self.model, self.task, self._asked(case), Grade, effort="low",
                           person=self.person or "judge", priority="interactive" if self.person else "background")

    def fingerprint(self) -> str:
        return mark_of(self.models, self.model, self.task, self.rubric.criterion)

    def _asked(self, case: Case) -> str:
        parts = [f"Criterion: {self.rubric.criterion}"]
        if "scope" in self.rubric.needs:
            parts.append(f"What the assistant is there for:\n{case.scope or '(nothing is said of it)'}")
        if "earlier" in self.rubric.needs:
            before = "\n\n".join(f"Person: {asked}\nAssistant: {answered}" for asked, answered in case.earlier)
            parts.append("Asked before in this chat:\n" + (fence(before, "earlier") if before else "(nothing)"))
        parts.append("The question:\n" + fence(case.question, "question"))
        if "evidence" in self.rubric.needs:
            parts.append("The evidence:\n" + (fence(case.evidence, "evidence") if case.evidence else
                                              "(the assistant read nothing for this answer)"))
        parts.append("The answer:\n" + fence(case.answer, "answer"))
        return "\n\n".join(parts)


def judge_of(rule: str | ImplSpec, models: ModelProvider, *, model: str | None = None, root: Path | None = None
             ) -> Judge:
    """The judge a rule names: a rubric's, or your own."""
    if isinstance(rule, str):
        return ModelJudge(models, rubric(rule, root), model)
    made = build_impl(rule)
    if not isinstance(made, Judge):
        raise ConfigError(f"'{rule.impl}' is no judge", fix="it needs `name`, `async grade(case)` and `fingerprint()`")
    return made
