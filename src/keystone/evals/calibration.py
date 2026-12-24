"""How far a judge can be trusted: its verdicts beside those of people, on the same answers."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from keystone.core import yamlio
from keystone.core.errors import ConfigError, Location
from keystone.core.project import field_problems
from keystone.core.strict import Strict
from keystone.evals.config import PARALLEL
from keystone.evals.judge import Judge, Judged
from keystone.evals.results import Rate, Results

ENOUGH = 30
"""Fewer labels than this say little about a judge."""


class Label(Judged):
    """An answer that a person graded."""

    met: bool | None = None
    """What the person says. None: nobody has graded it yet."""


class Labels(Strict):
    labels: list[Label] = Field(default_factory=list)

    @classmethod
    def load(cls, file: Path) -> Labels:
        data, lines = yamlio.load(file)
        try:
            return cls.model_validate(data or {})
        except ValidationError as exc:
            raise ConfigError(f"{file} holds no labels", problems=field_problems(exc, lines, ()),
                              location=Location(file=str(file))) from exc


class Disagreement(BaseModel):
    criterion: str
    conversation: str
    person: bool
    judge: str
    why: str


class Agreement(BaseModel):
    """A judge beside people. It counts as saying "met" only when it says so: unsure is not met, as in a run."""

    judge: str
    """The judge's fingerprint: another model or other instructions are another judge."""
    n: int
    agrees: Rate | None
    kappa: float | None
    """Agreement beyond chance: 1 is perfect, 0 what guessing gives. None when all the labels say the same."""
    waves_through: Rate | None
    """Of the answers that people called wrong: the share the judge let pass."""
    fails_wrongly: Rate | None
    """Of those they called right: the share the judge failed."""
    unsure: int
    disagreements: list[Disagreement]

    @property
    def enough(self) -> bool:
        return self.n >= ENOUGH


def _kappa(people: Sequence[bool], judged: Sequence[bool]) -> float | None:
    n = len(people)
    yes, said = sum(people) / n, sum(judged) / n
    chance = yes * said + (1 - yes) * (1 - said)
    if len(set(people)) < 2 or chance == 1:
        return None
    return (sum(p == j for p, j in zip(people, judged, strict=True)) / n - chance) / (1 - chance)


async def calibrate(judge: Judge, labels: Iterable[Label], *, parallel: int = PARALLEL) -> Agreement:
    """What `judge` says of answers that people graded."""
    graded, gate = [(one, one.met) for one in labels if one.met is not None], asyncio.Semaphore(parallel)
    if not graded:
        raise ConfigError("no label has been graded", fix="write `met: true` or `met: false` under each")

    async def ask(label: Label) -> tuple[bool, str, str]:
        async with gate:
            said = await judge.grade(Judged(**label.model_dump(exclude={"met"})))
        return said.verdict == "met", said.verdict, said.why

    said = await asyncio.gather(*(ask(label) for label, _ in graded))
    people, judged = [met for _, met in graded], [met for met, _, _ in said]
    return Agreement(
        judge=judge.fingerprint(), n=len(graded), kappa=_kappa(people, judged),
        agrees=Rate.of([float(p == j) for p, j in zip(people, judged, strict=True)]),
        waves_through=Rate.of([float(j) for p, j in zip(people, judged, strict=True) if not p]),
        fails_wrongly=Rate.of([float(not j) for p, j in zip(people, judged, strict=True) if p]),
        unsure=sum(verdict == "cannot_tell" for _, verdict, _ in said),
        disagreements=[Disagreement(criterion=label.criterion, conversation=label.conversation, person=person,
                                    judge=verdict, why=why)
                       for (label, person), (met, verdict, why) in zip(graded, said, strict=True) if met != person])


def to_label(results: Iterable[Results], known: Iterable[Label] = ()) -> list[Label]:
    """The answers a judge graded, for people to grade: without its verdict, which would lead them."""
    seen = {(one.criterion, one.conversation) for one in known}
    found = []
    for item in (g.item for r in results for run in r.runs for g in run.graded):
        if (item.criterion, item.conversation) not in seen:
            seen.add((item.criterion, item.conversation))
            found.append(Label(**item.model_dump()))
    return found


def _file(folder: str | Path, judge: str) -> Path:
    return Path(folder) / "judges" / f"{judge}.json"


def remember(folder: str | Path, agreement: Agreement) -> Path:
    """Keep what a judge was measured at beside the results, where reports look for it."""
    file = _file(folder, agreement.judge)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(agreement.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return file


def measured(folder: str | Path, judge: str | None) -> Agreement | None:
    """What this judge was measured at; None when it never was."""
    file = _file(folder, judge or "none")
    return Agreement.model_validate_json(file.read_bytes()) if file.is_file() else None
