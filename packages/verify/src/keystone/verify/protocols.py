"""Checks: a function over the submitted answer or report and the run's held results, returning issues. Write your
own with `@check`; it runs in the same single refusal as the built-ins."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol, cast, runtime_checkable

from pydantic import BaseModel

from keystone.core.addresses import GivenAddresses
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.pack import FigureRules, Pack
from keystone.core.plugins import Registry, registry
from keystone.core.references import cited_results
from keystone.core.results import Result, Results
from keystone.core.run import RunContext
from keystone.verify.held import Held, counts_cited
from keystone.verify.schemas import references_in

Target = Literal["answer", "report"]


@dataclass
class Issue:
    check: str
    path: str
    message: str
    once: bool = False
    """Said once: whether the writer did as told can't be checked, so it neither refuses again nor flags the answer."""
    style: bool = False
    """How it is written, not whether it holds: a reader is not told of it."""


@dataclass
class CheckContext:
    """What a check can read: the held results seen from the submitting agent, display and pack rules, and for
    orchestrators the plan items."""

    results: Results
    target: Target = "answer"
    display: Display = field(default_factory=lambda: DEFAULT_DISPLAY)
    pack: Pack | None = None
    plan_items: dict[str, str] = field(default_factory=dict)
    covered_items: set[str] = field(default_factory=set)
    max_chars: int | None = None
    given: GivenAddresses | None = None
    said: frozenset[float] = frozenset()
    """Numbers the agent was given: the person's own, and those of the request it got."""
    today: date | None = None
    """The run's day; None where a check runs outside of a run."""
    turns: list[dict[str, Any]] = field(default_factory=list)
    """The chat's earlier questions with what they answered (`keystone.context.recall.Turn`)."""
    asked: str = ""
    """The question, or what a member was asked for."""
    alone: bool = False
    """Nobody is there: the run began at a set time or because something happened."""
    done: frozenset[str] = frozenset()
    """The agent's tools that did their work for this question. One that was refused, or failed, is not among them."""
    does: dict[str, str] = field(default_factory=dict)
    """What the agent's tools do (`ToolMeta.does`), by their names."""
    before: frozenset[str] = frozenset()
    """The tools that did their work for an earlier question of the chat."""
    _held: dict[tuple[str, ...], Held] = field(default_factory=dict, repr=False)

    @property
    def figure_rules(self) -> FigureRules:
        return self.pack.figures if self.pack else FigureRules()

    def held(self, obj: BaseModel) -> Held:
        """What the numbers in `obj` are held against. Kept while it cites the same results: a list is walked once."""
        refs = references_in(obj)
        cited = cited_results(refs, self.results)
        counts = counts_cited(refs, len(cited))
        key = (*(r.id for r in cited), *map(str, sorted(counts)))
        if key not in self._held:
            self._held[key] = Held(self.results, cited, rules=self.figure_rules, display=self.display, said=self.said,
                                   counts=counts)
        return self._held[key]


@dataclass
class Draft:
    """An answer that passed the checks, as its person would read it."""

    obj: BaseModel
    """The same as it was handed in, with its references."""
    target: Target
    round: int
    """How often a draft of it was graded, this time included."""
    question: str
    text: str
    figures: dict[str, str]
    """What it cites, as it reads there."""
    cited: list[Result]
    earlier: list[dict[str, Any]]
    """The questions before in the chat, with their answers."""


@dataclass
class Grading:
    """What somebody else found of a draft."""

    unmet: list[Issue] = field(default_factory=list)
    open: list[Issue] = field(default_factory=list)
    """What could not be decided."""


class Grader(Protocol):
    """Reads a draft against what a good answer has, once the checks have nothing against it."""

    @property
    def name(self) -> str:
        """What its problems are listed under."""

    @property
    def most(self) -> int:
        """How often what is not met goes back."""

    async def __call__(self, draft: Draft, ctx: RunContext) -> Grading: ...


@runtime_checkable
class Check(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def applies_to(self) -> frozenset[Target]: ...

    def __call__(self, obj: BaseModel, ctx: CheckContext) -> list[Issue]: ...


@dataclass(frozen=True)
class FunctionCheck:
    name: str
    applies_to: frozenset[Target]
    fn: Callable[[BaseModel, CheckContext], list[Issue]]

    def __call__(self, obj: BaseModel, ctx: CheckContext) -> list[Issue]:
        return self.fn(obj, ctx)


CHECKS: Registry[Check] = registry("checks")


def check(name: str, applies_to: str | tuple[str, ...] = ("answer", "report"), *, replace: bool = False
          ) -> Callable[[Callable[[BaseModel, CheckContext], list[Issue]]], FunctionCheck]:
    """Register a check function under `name`."""
    targets = cast(frozenset[Target], frozenset((applies_to,) if isinstance(applies_to, str) else applies_to))

    def wrap(fn: Callable[[BaseModel, CheckContext], list[Issue]]) -> FunctionCheck:
        made = FunctionCheck(name=name, applies_to=targets, fn=fn)
        CHECKS.register(name, made, replace=replace)
        return made

    return wrap
