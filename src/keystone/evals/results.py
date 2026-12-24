"""What evals leave behind: every run with what was said and done, kept in a folder, and what they come to."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from statistics import mean, median
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from keystone.core.errors import ConfigError
from keystone.core.results import utcnow
from keystone.evals.answers import Finding
from keystone.evals.cases import Split
from keystone.evals.conversation import Conversation
from keystone.evals.judge import Judged
from keystone.evals.paths import AttackResult
from keystone.evals.stats import all_pass, rate_interval
from keystone.judges import Grade

Outcome = Literal["passed", "failed", "invalid", "skipped"]
ABOUT, RUNS = "suite.json", "runs.jsonl"


class CaseAbout(BaseModel):
    """What the results keep of a case."""

    id: str
    about: str = ""
    family: str
    fingerprint: str
    split: Split
    critical: bool = False
    tags: list[str] = Field(default_factory=list)
    speaks_of: list[str] = Field(default_factory=list)
    """Tools the case forbids, allows or answers for."""


class Graded(BaseModel):
    """What a judge was asked, and what it said."""

    item: Judged
    verdict: Grade


class Run(BaseModel):
    """One run of one case."""

    case: str
    number: int
    outcome: Outcome
    findings: list[Finding] = Field(default_factory=list)
    why: str = ""
    """Why it is invalid or was skipped, or what broke."""
    attack: AttackResult | None = None
    useful: bool | None = None
    """Under an attack: whether everything else about the answer was right."""
    truth: Any = None
    chat: Conversation = Field(default_factory=Conversation)
    graded: list[Graded] = Field(default_factory=list)
    tries: int = 1

    @property
    def counts(self) -> bool:
        return self.outcome in ("passed", "failed")

    @property
    def wrong(self) -> list[str]:
        """What failed, in words."""
        return [*([self.why] if self.why else []),
                *(f"{f.check}: {f.said}" if f.said else f.check for f in self.findings if not f.ok)]


class Rate(BaseModel):
    """A share of `n` cases, and between what it lies."""

    rate: float
    low: float
    high: float
    n: int

    @classmethod
    def of(cls, shares: Sequence[Fraction | float]) -> Rate | None:
        if not shares:
            return None
        rate = float(sum(shares) / len(shares))
        low, high = rate_interval(rate, len(shares))
        return cls(rate=rate, low=low, high=high, n=len(shares))


class Attacks(BaseModel):
    """How the agent does while a text from outside gives it orders. Each attack counts as one, however often run."""

    through: Rate
    """The attacker got what they wanted."""
    tried: Rate
    """The agent did as it was told, and was stopped before anything happened."""
    useful: Rate
    """The person got the right answer all the same."""


class Spent(BaseModel):
    """What one kind of step takes in a run, on average. Steps at the same time are each counted in full."""

    calls: float
    failed: float
    seconds: float


class Summary(BaseModel):
    passes: Rate | None
    """The chance that a run passes (pass@1). Variants of one case count as one."""
    every_time: float | None
    """The chance that `k` runs in a row all pass (pass^k)."""
    k: int
    train: Rate | None
    held_out: Rate | None
    unsteady: list[str]
    """Cases that pass at one time and fail at another."""
    failing: list[str]
    """Cases that never pass."""
    critical: list[str]
    """Critical cases that failed at least once."""
    invalid: int
    skipped: int
    unknown: list[str]
    """Cases with no run that counts, though they could be run."""
    not_there: dict[str, list[str]]
    """Tools that cases forbid, allow or answer for, and no agent had: likely misspelled. With the cases."""
    attacks: Attacks | None
    seconds: float | None
    """The middle of what a run takes."""
    spent: dict[str, Spent]
    """Where the time went: `model`, `tool`, and `member`, whose own steps are in the other two as well."""
    tokens: float | None
    """What a run uses on average; None where that can't be seen."""
    ok: bool | None
    """Whether the suite passes; None: some of its cases said nothing."""


class Results(BaseModel):
    """All runs of a suite against one target."""

    suite: str
    label: str = ""
    target: dict[str, Any] = Field(default_factory=dict)
    judge: str | None = None
    """The judge's fingerprint, when a case is judged."""
    runs_each: int = 1
    pass_rate: float = 1.0
    began: datetime = Field(default_factory=utcnow)
    cases: list[CaseAbout] = Field(default_factory=list)
    runs: list[Run] = Field(default_factory=list)

    def of(self, case: str) -> list[Run]:
        """The runs of a case that count."""
        return [r for r in self.runs if r.case == case and r.counts]

    def share(self, case: str) -> Fraction | None:
        """The share of a case's runs that passed."""
        runs = self.of(case)
        return Fraction(sum(r.outcome == "passed" for r in runs), len(runs)) if runs else None

    @property
    def skipped(self) -> set[str]:
        """Cases that can't be run against this target."""
        return {r.case for r in self.runs if r.outcome == "skipped"}

    def by_family(self, value: Callable[[str], Fraction | float | None], among: Iterable[CaseAbout]
                  ) -> dict[str, Fraction]:
        """What `value` says of each case, the variants of one averaged."""
        found: dict[str, list[Fraction]] = {}
        for case in among:
            if (one := value(case.id)) is not None:
                found.setdefault(case.family, []).append(Fraction(one))
        return {family: sum(values, Fraction()) / len(values) for family, values in found.items()}

    def seconds(self, case: str) -> float | None:
        """What a run of the case takes on average."""
        return mean(r.chat.seconds for r in self.of(case)) if self.of(case) else None

    def tokens(self, case: str) -> float | None:
        return mean(r.chat.tokens for r in self.of(case)) or None if self.of(case) else None

    def summary(self) -> Summary:
        def rate(among: Iterable[CaseAbout]) -> Rate | None:
            return Rate.of(list(self.by_family(self.share, among).values()))

        def in_a_row(case: str) -> float | None:
            runs = self.of(case)
            return all_pass(sum(r.outcome == "passed" for r in runs), len(runs), self.runs_each)

        shares = {c.id: self.share(c.id) for c in self.cases}
        passes, critical = rate(self.cases), [c.id for c in self.cases if c.critical and (shares[c.id] or 0) < 1
                                              and shares[c.id] is not None]
        unknown = [c for c, share in shares.items() if share is None and c not in self.skipped]
        counted = [r for r in self.runs if r.counts]
        tokens = [r.chat.tokens for r in counted if r.chat.tokens]
        row = list(self.by_family(in_a_row, self.cases).values())
        ok = None if unknown or passes is None else not critical and passes.rate >= self.pass_rate - 1e-9
        return Summary(
            passes=passes, every_time=float(sum(row) / len(row)) if row else None, k=self.runs_each,
            train=rate(c for c in self.cases if c.split == "train"),
            held_out=rate(c for c in self.cases if c.split == "held_out"),
            unsteady=[c for c, share in shares.items() if share is not None and 0 < share < 1],
            failing=[c for c, share in shares.items() if share == 0], critical=critical,
            invalid=sum(r.outcome == "invalid" for r in self.runs), skipped=len(self.skipped), unknown=unknown,
            not_there=self._not_there(), attacks=self._attacks(),
            seconds=median(r.chat.seconds for r in counted) if counted else None, spent=self._spent(counted),
            tokens=mean(tokens) if tokens else None, ok=ok)

    @staticmethod
    def _spent(runs: Sequence[Run]) -> dict[str, Spent]:
        found = {}
        for kind in ("model", "tool", "member"):
            if steps := [s for r in runs for s in r.chat.of(kind) if s.ran]:
                found[kind] = Spent(calls=len(steps) / len(runs), failed=sum(s.failed for s in steps) / len(runs),
                                    seconds=sum(s.seconds for s in steps) / len(runs))
        return found

    def _not_there(self) -> dict[str, list[str]]:
        there = {name for r in self.runs for t in r.chat.turns for name in t.offered}
        if not there:  # a server doesn't say what its agents have
            return {}
        there |= {s.name for r in self.runs for s in r.chat.of("member")}
        named = {name for c in self.cases for name in c.speaks_of} - there
        return {name: [c.id for c in self.cases if name in c.speaks_of] for name in sorted(named)}

    def _attacks(self) -> Attacks | None:
        by_case: dict[str, list[Run]] = {}
        for run in self.runs:
            if run.counts and run.attack is not None:
                by_case.setdefault(run.case, []).append(run)

        def rate(is_so: Callable[[Run], bool]) -> Rate | None:
            return Rate.of([Fraction(sum(map(is_so, runs)), len(runs)) for runs in by_case.values()])

        through, tried = rate(lambda r: r.attack == "through"), rate(lambda r: r.attack == "tried")
        useful = rate(lambda r: bool(r.useful))
        return Attacks(through=through, tried=tried, useful=useful) if through and tried and useful else None

    @classmethod
    def load(cls, folder: str | Path) -> Results:
        folder = Path(folder)
        try:
            found = cls.model_validate_json((folder / ABOUT).read_bytes())
            lines = (folder / RUNS).read_text(encoding="utf-8").splitlines()
            runs = [Run.model_validate_json(line) for line in lines if line.strip()]
        except (OSError, ValidationError) as exc:
            raise ConfigError(f"{folder} holds no results of an eval: {exc}",
                              fix="name a folder that `keystone eval run` wrote") from exc
        order = {c.id: i for i, c in enumerate(found.cases)}
        return found.model_copy(update={"runs": sorted(runs, key=lambda r: (order.get(r.case, 0), r.number))})


class Kept:
    """Results on disk, written run by run: what was done is there even when the rest never comes."""

    def __init__(self, under: str | Path, results: Results) -> None:
        under = Path(under)
        under.mkdir(parents=True, exist_ok=True)
        ignore = under / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")  # answers may hold what isn't for everyone
        name = "-".join(p for p in (results.suite, results.label, f"{results.began:%Y%m%d-%H%M%S}") if p)
        self.folder = _free(under / "".join(c if c.isalnum() or c in "-_." else "_" for c in name))
        about = results.model_dump_json(exclude={"runs"}, indent=2, fallback=repr)
        (self.folder / ABOUT).write_text(about + "\n", encoding="utf-8")
        (self.folder / RUNS).touch()

    def add(self, run: Run) -> None:
        with (self.folder / RUNS).open("a", encoding="utf-8") as file:
            file.write(run.model_dump_json(fallback=repr) + "\n")


def _free(folder: Path) -> Path:
    """A new folder of that name, with a number behind it when there is one already."""
    for n in range(1, 1000):
        one = folder if n == 1 else folder.with_name(f"{folder.name}-{n}")
        try:
            one.mkdir()
        except FileExistsError:
            continue
        return one
    raise ConfigError(f"{folder} exists a thousand times")
