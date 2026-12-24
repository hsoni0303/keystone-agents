"""The statistics of evals, exact or made for few cases. The unit is the case, never the single run: k runs of one case
say more about that case, not about the next question somebody asks."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from fractions import Fraction
from statistics import NormalDist, mean

Interval = tuple[float, float]
LEVEL, POWER = 0.95, 0.8
"""How sure an interval is, and how likely the cases that are said to be needed show a difference."""
Z = NormalDist().inv_cdf((1 + LEVEL) / 2)


def rate_interval(rate: float, n: int) -> Interval:
    """Wilson's score interval of a rate over `n` cases. It has a width at 0% and 100% too. Where a case counts with
    the share of its runs that passed, the spread is at most that of a yes or no, so it is wide enough."""
    if n == 0:
        return 0.0, 1.0
    shrunk = 1 + Z * Z / n
    middle = (rate + Z * Z / (2 * n)) / shrunk
    half = Z * math.sqrt(rate * (1 - rate) / n + Z * Z / (4 * n * n)) / shrunk
    return max(0.0, middle - half), min(1.0, middle + half)


def all_pass(passed: int, runs: int, k: int) -> float | None:
    """The chance that k new runs all pass, without bias, from `runs` runs of which `passed` did. None with fewer than
    k runs."""
    return math.comb(passed, k) / math.comb(runs, k) if runs >= k else None


def sign_flip(differences: Sequence[Fraction]) -> float:
    """How likely a mean at least this far from zero is when each difference could as well have had the other sign: the
    exact two-sided paired test. With one run a case it is McNemar's exact test."""
    moved = [d for d in differences if d]
    if not moved:
        return 1.0
    unit = math.lcm(*(d.denominator for d in moved))
    sizes = [int(abs(d) * unit) for d in moved]
    sums: Counter[int] = Counter({0: 1})
    for size in sizes:
        after: Counter[int] = Counter()
        for total, ways in sums.items():
            after[total + size] += ways
            after[total - size] += ways
        sums = after
    seen = abs(int(sum(moved) * unit))
    return float(Fraction(sum(ways for total, ways in sums.items() if abs(total) >= seen), 2 ** len(sizes)))


def _correlation(a: Sequence[float], b: Sequence[float]) -> float:
    ma, mb = mean(a), mean(b)
    spread = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True)) / spread if spread else 0.0


def difference_interval(a: Sequence[float], b: Sequence[float]) -> Interval:
    """The interval of mean(b) - mean(a) over the same cases: Newcombe's square-and-add of the two score intervals,
    with their correlation."""
    if not a:
        return -1.0, 1.0
    pa, pb, r = mean(a), mean(b), _correlation(a, b)
    (la, ua), (lb, ub) = rate_interval(pa, len(a)), rate_interval(pb, len(b))

    def reach(down: float, up: float) -> float:
        return math.sqrt(max(0.0, down * down - 2 * r * down * up + up * up))

    return pb - pa - reach(pb - lb, ua - pa), pb - pa + reach(ub - pb, pa - la)


def cases_needed(differences: Sequence[float]) -> int | None:
    """About how many cases would show a difference of the size seen; None when none was seen."""
    middle = mean(differences) if differences else 0.0
    if not middle:
        return None
    spread = mean((d - middle) ** 2 for d in differences)
    return max(len(differences), math.ceil((Z + NormalDist().inv_cdf(POWER)) ** 2 * spread / middle ** 2))


def _signed_ranks(n: int) -> list[int]:
    """How many of the 2^n ways to give the ranks 1 to n a sign have each sum of the positive ones."""
    ways = [1]
    for rank in range(1, n + 1):
        longer = ways + [0] * rank
        for total, count in enumerate(ways):
            longer[total + rank] += count
        ways = longer
    return ways


def ratio(a: Sequence[float], b: Sequence[float]) -> tuple[float, Interval | None] | None:
    """How many times as much b takes as a over the same cases (time, tokens): the Hodges-Lehmann middle of the paired
    ratios and its exact signed-rank interval, so that one slow case doesn't decide. No interval with too few cases."""
    logs = [math.log(y / x) for x, y in zip(a, b, strict=True) if x > 0 and y > 0]
    if not logs:
        return None
    pairs = sorted((x + y) / 2 for i, x in enumerate(logs) for y in logs[i:])
    half = len(pairs) // 2
    middle = pairs[half] if len(pairs) % 2 else (pairs[half - 1] + pairs[half]) / 2
    ways, below, cut = _signed_ranks(len(logs)), 0, 0
    for cut, count in enumerate(ways):  # noqa: B007 - read after the loop
        below += count
        if below / 2 ** len(logs) > (1 - LEVEL) / 2:
            break
    if cut == 0:
        return math.exp(middle), None
    return math.exp(middle), (math.exp(pairs[cut - 1]), math.exp(pairs[-cut]))
