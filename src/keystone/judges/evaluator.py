"""Evaluators as openevals and LangSmith have them: a function called with `inputs`, `outputs` and what else it takes,
which gives `{key, score, comment}`, or several of these."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from keystone.core.plugins import called, import_object
from keystone.judges.asking import Grade

if TYPE_CHECKING:
    from keystone.judges.judging import Case


@dataclass(frozen=True)
class Scored:
    score: float | None
    """None: it could not tell."""
    comment: str = ""
    key: str = ""


def _read(said: Any) -> Scored:
    def has(name: str) -> Any:
        return said.get(name) if isinstance(said, Mapping) else getattr(said, name, None)

    score = has("score") if isinstance(said, Mapping) or hasattr(said, "score") else said
    return Scored(None if score is None else float(score), str(has("comment") or ""), str(has("key") or ""))


async def evaluated(function: Callable[..., Any], **given: Any) -> list[Scored]:
    """What an evaluator says, called with as much of `given` as it takes."""
    takes = inspect.signature(function).parameters
    if not any(p.kind is p.VAR_KEYWORD for p in takes.values()):
        given = {name: value for name, value in given.items() if name in takes}
    said = await called(function, **given)
    return [_read(one) for one in (said if isinstance(said, list) else [said])]


class Evaluator:
    """An evaluator as a judge. It is called with `inputs`, `outputs` and, if it takes it, `context` (what the assistant
    read):

        {impl: keystone.judges:Evaluator, config: {name: concise, call: my.evals:concise}}
    """

    def __init__(self, name: str, call: str | Callable[..., Any], good_from: float = 0.5) -> None:
        """`good_from`: the lowest number that still counts as good, for a score that is not yes or no."""
        self.name, self.good_from = name, good_from
        self.call: Callable[..., Any] = import_object(call) if isinstance(call, str) else call
        self._what = call if isinstance(call, str) else getattr(call, "__qualname__", type(call).__name__)

    async def grade(self, case: Case) -> Grade:
        said = (await evaluated(self.call, inputs=case.question, outputs=case.answer, context=case.evidence))[0]
        if said.score is None:
            return Grade(verdict="cannot_tell", why=said.comment)
        return Grade(verdict="met" if said.score >= self.good_from else "not_met", why=said.comment)

    def fingerprint(self) -> str:
        return str(self._what)
