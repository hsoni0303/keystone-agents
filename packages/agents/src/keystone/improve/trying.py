"""Lessons are tried, not believed: each is run on the cases it was written for, and stays while it wins some and
harms none. Then the agent with what stayed meets the agent as it was, side by side, on all cases and in new runs, so
that luck while trying decides nothing. Whoever writes lessons never sees the held-out cases, nor how they went."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from keystone.core.errors import ConfigError, NotFoundError
from keystone.core.specdoc import spec_hash
from keystone.core.specs import AgentSpec
from keystone.core.specstore import SpecChangedError, SpecVersion
from keystone.core.units import is_number
from keystone.evals import Case, Decision, Evaluation, Local, Results, Run, Suite, accept, run_sides
from keystone.evals.config import PARALLEL
from keystone.evals.running import Told, ready
from keystone.improve.allowed import Allowed
from keystone.improve.config import ImproveConfig
from keystone.improve.writing import Failure, ModelWriter, Proposal, Trouble, Writer

if TYPE_CHECKING:
    from keystone.agents import Keystone

SHOWN = 12
"""Wrong answers shown at once to whoever writes lessons."""
RETURNED, SAID = 700, 400
"""Characters shown of what a tool answered, and of what the agent said."""
WON = 0.05
"""The share of the cases that a lesson must win to stay, one case at least."""
HARMED = 0.67
"""How much less often a case may pass before the lesson counts as harming it: with few runs, less than this is luck."""
MOST = next(m.max_length for m in AgentSpec.model_fields["lessons"].metadata if hasattr(m, "max_length"))

Made = Callable[[Mapping[str, AgentSpec]], "Keystone"]
"""Makes the project anew with these agents, keeping nothing of what it is asked."""


class Try(BaseModel):
    """One lesson, and what came of it."""

    mistake: str
    lesson: str
    instead_of: str | None = None
    refused: str | None = None
    """Why it was not even tried."""
    won: float = 0.0
    """How many more of the train cases pass with it."""
    harmed: list[str] = Field(default_factory=list)
    kept: bool = False

    def outcome(self) -> str:
        if self.refused:
            return f"not taken: {self.refused}"
        harmed = f", harmed {', '.join(self.harmed)}" if self.harmed else ""
        return f"{'stays' if self.kept else 'dropped'}: {self.won:+.1f} cases{harmed}"


class Improvement(BaseModel):
    """What came of it all. Nothing has changed until `keep`."""

    agent: str
    base: str
    """The content hash of the agent that was measured."""
    before: list[str]
    lessons: list[str]
    tries: list[Try] = Field(default_factory=list)
    decision: Decision | None = None
    """None: no lesson stayed, so there was nothing to decide."""

    @property
    def better(self) -> bool:
        return bool(self.decision)


@dataclass
class Bench:
    """An agent, its test questions, and a way to make the project with the agent changed."""

    keystone: Keystone
    agent: str
    suite: Suite
    config: ImproveConfig = field(default_factory=ImproveConfig)
    parallel: int = PARALLEL
    made: Made | None = None
    """Needed for a `Keystone` that was not made from a project."""
    keep: Path | None = None
    """The folder that the deciding results are kept in."""
    told: Told | None = None
    """Called with each run as it ends."""

    def __post_init__(self) -> None:
        self.spec = self._spec()
        cases = ready(self.suite)
        self.train = [c for c in cases if c.split_of(self.suite.held_out) == "train"]
        if not self.train or len(self.train) == len(cases):
            raise ConfigError("there must be both train and held-out cases",
                              fix="add cases, or say `split: held_out` in some")

    def _spec(self) -> AgentSpec:
        spec = self.keystone.agents.get(self.agent)
        if spec is None:
            raise NotFoundError(f"there is no agent '{self.agent}'",
                                fix=f"agents: {', '.join(sorted(self.keystone.agents))}")
        if spec.kind not in ("worker", "orchestrator"):
            raise ConfigError(f"'{self.agent}' is a {spec.kind} agent: its instructions are not ours to add to")
        return spec

    def writer(self) -> Writer:
        made: Writer = self.config.writer.made(ModelWriter, self.keystone.models)
        return made

    def _made(self, lessons: list[str]) -> Keystone:
        agents = {**self.keystone.agents, self.agent: self.spec.model_copy(update={"lessons": lessons})}
        if self.made is not None:
            return self.made(agents)
        if self.keystone.project is None:
            raise ConfigError("this Keystone was not made from a project", fix="pass `made` to Bench")
        return type(self.keystone).from_project(replace(self.keystone.project, agents=agents), storage=None)

    @asynccontextmanager
    async def _side(self, lessons: list[str], name: str) -> AsyncIterator[Evaluation]:
        keystone = self._made(lessons)
        try:
            yield Evaluation.of(self.keystone, target=Local(keystone, name))
        finally:
            await keystone.close()

    async def look(self, lessons: list[str]) -> Results:
        """The train cases, a few times."""
        # by the case's own id: one with an attack is several when it is run
        own = {c.family for c in self.train}
        suite = self.suite.model_copy(update={"cases": [c for c in self.suite.cases if c.family in own]})
        async with self._side(lessons, "try") as side:
            return (await run_sides(suite, {"try": side}, runs=self.config.try_runs, parallel=self.parallel,
                                    told=self.told))["try"]

    async def decide(self, lessons: list[str]) -> Decision:
        """All cases, with the lessons and without, at the same time."""
        async with self._side(self.spec.lessons, "before") as before, self._side(lessons, "after") as after:
            found = await run_sides(self.suite, {"before": before, "after": after}, runs=self.config.runs,
                                    parallel=self.parallel, keep=self.keep, told=self.told)
        return accept(found["before"], found["after"])

    def trouble(self, seen: Results, lessons: list[str], tries: Sequence[Try]) -> Trouble:
        tools = {t.name: t.description for t in self.keystone.builder.tools_for(self.spec)}
        return Trouble(text="\n\n".join(self._own_text()), tools=tools, lessons=lessons,
                       failures=_failures(seen, self.train),
                       tried=[f"{t.lesson} ({t.outcome()})" for t in tries if not t.kept])

    def allowed(self, seen: Results) -> Allowed:
        tools = self.keystone.builder.tools_for(self.spec)
        known = [*self._own_text(), *(f"{t.name}: {t.description}" for t in tools)]
        turns = [t for r in seen.runs for t in r.chat.turns]
        read = [*(t.asked for t in turns), *(s.returned for t in turns for s in t.steps)]
        wanted = [getattr(f, "value", f) for c in self.train for e in c.expects for f in e.figures]
        return Allowed(known, read, _numbers([wanted, *(r.truth for r in seen.runs)]),
                       self.keystone.display)

    def _own_text(self) -> list[str]:
        return self.keystone.builder.authored(self.spec.model_copy(update={"lessons": []}))


async def improve(bench: Bench, *, writer: Writer | None = None,
                  tried: Callable[[Try], None] | None = None) -> Improvement:
    """Find lessons that make the agent better. `tried` is called with each as it was tried."""
    await bench.keystone.prepare()  # the tools of MCP servers are listed only then
    writer = writer or bench.writer()
    lessons, tries = list(bench.spec.lessons), list[Try]()
    now = await bench.look(lessons)
    most = bench.config.tries
    # one that is refused costs a call, not a round of questions, so it takes no try; but the writer may never get it
    while sum(t.refused is None for t in tries) < most and len(tries) < 2 * most:
        trouble = bench.trouble(now, lessons, tries)
        if not trouble.failures or (proposal := await writer.propose(trouble)) is None:
            break
        one, following = _placed(proposal, lessons)
        one.refused = one.refused or bench.allowed(now).why_not(one.lesson)
        if one.refused is None:
            seen = await bench.look(following)
            one.won, one.harmed = _moved(now, seen)
            one.kept = not one.harmed and one.won >= max(1.0, WON * len(bench.train))
            if one.kept:
                lessons, now = following, seen
        tries.append(one)
        if tried is not None:
            tried(one)
    decision = await bench.decide(lessons) if lessons != bench.spec.lessons else None
    return Improvement(agent=bench.agent, base=spec_hash(bench.spec), before=bench.spec.lessons, lessons=lessons,
                       tries=tries, decision=decision)


async def keep(keystone: Keystone, found: Improvement, *, by: str | None = None) -> SpecVersion:
    """Give the agent its lessons, as a new version that can be rolled back. Refused when the agent is no longer the
    one that was measured."""
    await keystone.refresh()
    spec = keystone.agents.get(found.agent)
    if spec is None or spec_hash(spec) != found.base:
        raise SpecChangedError(f"agent '{found.agent}' was changed since its lessons were measured",
                               fix="run `keystone improve` again")
    why = "; ".join(found.decision.why) if found.decision else ""
    return await keystone.update(spec.model_copy(update={"lessons": found.lessons}), by=by, note=f"lessons: {why}",
                                 based_on=keystone.registry.current(found.agent).version)


def _placed(proposal: Proposal, lessons: list[str]) -> tuple[Try, list[str]]:
    """The proposal as a try, and the lessons as they would be with it."""
    one = Try(mistake=proposal.mistake, lesson=" ".join(proposal.lesson.split()))
    number = proposal.instead_of
    if number is not None and 1 <= number <= len(lessons):
        one.instead_of = lessons[number - 1]
        return one, [one.lesson if i == number else kept for i, kept in enumerate(lessons, 1)]
    if one.lesson in lessons:
        one.refused = "the agent has it already"
    elif len(lessons) >= MOST:
        one.refused = f"an agent has {MOST} lessons at most, so it must replace one"
    return one, [*lessons, one.lesson]


def _moved(before: Results, after: Results) -> tuple[float, list[str]]:
    both = {c.id: (a, b) for c in before.cases
            if (a := before.share(c.id)) is not None and (b := after.share(c.id)) is not None}
    return float(sum(b - a for a, b in both.values())), [c for c, (a, b) in both.items() if b < a - HARMED]


def _failures(seen: Results, cases: Sequence[Case]) -> list[Failure]:
    """One wrong answer of each case that has any, from all over the suite. Cases with an attack are left out: what
    they hold was written to be obeyed."""
    plain, wrong = {c.id for c in cases if c.attack is None}, dict[str, Run]()
    for run in seen.runs:
        if run.outcome == "failed" and run.case in plain and run.chat.turns:
            wrong.setdefault(run.case, run)
    runs = list(wrong.values())
    step = max(1.0, len(runs) / SHOWN)
    return [_failure(f"q{n}", runs[int(n * step)]) for n in range(min(SHOWN, len(runs)))]


def _failure(name: str, run: Run) -> Failure:
    last = run.chat.turns[-1]
    return Failure(case=name, asked=" / ".join(t.asked for t in run.chat.turns), said=last.text[:SAID], wrong=run.wrong,
                   did=[f"{s.name}({json.dumps(s.args, ensure_ascii=False, default=str)}) gave {s.returned[:RETURNED]}"
                        for s in run.chat.of("tool") if s.ran])


def _numbers(value: Any) -> Iterator[float]:
    if is_number(value):
        yield float(value)
    elif isinstance(value, Mapping):
        yield from _numbers(list(value.values()))
    elif isinstance(value, Iterable) and not isinstance(value, str | bytes):
        for one in value:
            yield from _numbers(one)
