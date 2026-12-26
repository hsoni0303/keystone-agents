"""Two results of the same cases beside each other, and the rule by which a change is taken over: it wins on the cases
it was made with, and loses nothing on cases it never saw."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, Field

from keystone.evals.results import CaseAbout, Results
from keystone.evals.stats import cases_needed, difference_interval, ratio, sign_flip

ALPHA = 0.05


class Difference(BaseModel):
    """How much more often `b` passes than `a`, over the same cases."""

    cases: int
    a: float
    b: float
    difference: float
    low: float
    high: float
    p: float
    """How likely a difference this large is when the two are equally good (exact, two-sided)."""
    better: list[str]
    worse: list[str]
    needed: int | None
    """About how many cases would show a difference of this size."""

    @property
    def sure(self) -> bool:
        return self.p <= ALPHA


class Times(BaseModel):
    """How many times as much `b` takes as `a`."""

    ratio: float
    low: float | None = None
    high: float | None = None
    """None: too few cases to say between what it lies."""


class Comparison(BaseModel):
    a: str
    b: str
    all: Difference | None
    """None: they share no case."""
    train: Difference | None
    held_out: Difference | None
    seconds: Times | None
    tokens: Times | None
    critical: list[str]
    """Critical cases that `b` fails more often than `a`."""
    left_out: list[str]
    """Cases that only one of them has or could run, that were changed in between, or without a run that counts."""


def _difference(a: dict[str, Fraction], b: dict[str, Fraction]) -> Difference | None:
    if not a:
        return None
    moved = {family: b[family] - a[family] for family in a}
    left, right = [float(v) for v in a.values()], [float(b[f]) for f in a]
    low, high = difference_interval(left, right)
    middle = float(sum(moved.values()) / len(moved))
    return Difference(cases=len(a), a=sum(left) / len(left), b=sum(right) / len(right), difference=middle, low=low,
                      high=high, p=sign_flip(list(moved.values())), better=[f for f, d in moved.items() if d > 0],
                      worse=[f for f, d in moved.items() if d < 0],
                      needed=cases_needed([float(d) for d in moved.values()]))


def compare(a: Results, b: Results, *, names: tuple[str, str] | None = None) -> Comparison:
    """`b` against `a`, paired by case: only what both ran, unchanged, is compared."""
    marks = {c.id: c.fingerprint for c in a.cases}
    shared = [c for c in b.cases if marks.get(c.id) == c.fingerprint
              and a.share(c.id) is not None and b.share(c.id) is not None]
    ids = {c.id for c in shared} | (a.skipped & b.skipped)

    def passed(among: Sequence[CaseAbout]) -> Difference | None:
        return _difference(a.by_family(a.share, among), b.by_family(b.share, among))

    def times(of: Callable[[Results], Callable[[str], float | None]]) -> Times | None:
        left, right = a.by_family(of(a), shared), b.by_family(of(b), shared)
        both = [f for f in left if f in right]
        found = ratio([float(left[f]) for f in both], [float(right[f]) for f in both])
        if found is None:
            return None
        low, high = found[1] or (None, None)
        return Times(ratio=found[0], low=low, high=high)

    return Comparison(
        a=names[0] if names else a.label or "a", b=names[1] if names else b.label or "b", all=passed(shared),
        train=passed([c for c in shared if c.split == "train"]),
        held_out=passed([c for c in shared if c.split == "held_out"]),
        seconds=times(lambda r: r.seconds), tokens=times(lambda r: r.tokens),
        critical=[c.id for c in shared if c.critical and (b.share(c.id) or 0) < (a.share(c.id) or 0)],
        left_out=sorted(({c.id for c in a.cases} | {c.id for c in b.cases}) - ids))


class Measured(BaseModel):
    """What share of some cases passed, before a change and after it."""

    cases: int
    before: float
    after: float


class Decision(BaseModel):
    """Whether a change is taken over. It never names a held-out case: whoever made the change may read it."""

    verdict: Literal["accepted", "refused", "unclear"]
    why: list[str]
    measured: dict[Literal["train", "held_out"], Measured] = Field(default_factory=dict)
    """The numbers behind it, to be shown."""

    def __bool__(self) -> bool:
        return self.verdict == "accepted"


def accept(before: Results, after: Results, *, alpha: float = ALPHA, tried: int = 1, margin: float = 0.0) -> Decision:
    """Whether `after` replaces `before`. It must pass more of the train cases than chance explains, and no fewer of
    the held-out ones (`margin`: how much fewer is still fine). `tried`: how many changes were tried on these cases,
    this one included; the best of many looks good by luck, so each needs to win more clearly. `unclear` means that
    more cases or runs may still show it: keep `before`."""
    found = compare(before, after)
    refused, unclear = [], []
    if found.critical:
        hidden = {c.id for c in after.cases if c.split == "held_out"}
        named = [c for c in found.critical if c not in hidden]
        refused.append(f"critical cases fail more often: {', '.join(named) or 'held-out ones'}")
    if found.left_out:
        unclear.append(f"{len(found.left_out)} cases can't be compared")
    train, held_out = found.train, found.held_out
    if train is None or held_out is None:
        unclear.append("there must be both train and held-out cases")
    if train is not None:
        said = f"train: {_change(train)}"
        if train.difference <= 0:
            refused.append(f"{said}, no win")
        elif train.p > alpha / max(1, tried):
            unclear.append(f"{said}, which may be chance (p={train.p:.3g}"
                           + (f", {tried} changes tried)" if tried > 1 else ")"))
    if held_out is not None and held_out.difference < -margin - 1e-9:
        (refused if held_out.p <= alpha else unclear).append(f"held-out: {_change(held_out)}, a loss")
    parts: list[tuple[Literal["train", "held_out"], Difference | None]] = [("train", train), ("held_out", held_out)]
    measured = {name: Measured(cases=part.cases, before=part.a, after=part.b) for name, part in parts if part}
    if refused or unclear:
        return Decision(verdict="refused" if refused else "unclear", why=refused + unclear, measured=measured)
    return Decision(verdict="accepted", measured=measured, why=[f"{name}: {_change(part)}" for name, part in
                                             (("train", train), ("held-out", held_out)) if part is not None])


def _change(found: Difference) -> str:
    return f"{found.a:.0%} to {found.b:.0%} over {found.cases} cases"
