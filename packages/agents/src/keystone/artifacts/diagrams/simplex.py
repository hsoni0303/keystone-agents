"""Where things go on one line, when some must keep a distance and some should be near each other: solved exactly, as
Graphviz does it for the levels of a graph and for the places on each level (network simplex, Gansner and
others 1993)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

NEAR = 1e-6
MOST_STEPS = 4_000
"""Far more than a diagram needs; every step on the way is a valid placing."""


class Gap(NamedTuple):
    """`after` stands at least `least` behind `before`; the more `weight`, the nearer to that."""

    before: int
    after: int
    least: float
    weight: float = 0.0


def solve(count: int, gaps: Sequence[Gap]) -> list[float]:
    """A place for each of `count` things that keeps every gap and makes the weighted distances the shortest in sum.
    The gaps must not go round in a circle."""
    if not count:
        return []
    at = _earliest(count, gaps)
    edges = list(gaps)
    tree = _tight_tree(count, edges, at)
    pull = [0.0] * count
    for gap in edges:
        pull[gap.after] += gap.weight
        pull[gap.before] -= gap.weight
    for _ in range(MOST_STEPS):
        if not _improved(edges, tree, pull, at):
            break
    first = min(at)
    return [place - first for place in at]


def _earliest(count: int, gaps: Sequence[Gap]) -> list[float]:
    behind: list[list[Gap]] = [[] for _ in range(count)]
    waits = [0] * count
    for gap in gaps:
        behind[gap.before].append(gap)
        waits[gap.after] += 1
    at, ready, done = [0.0] * count, [n for n in range(count) if not waits[n]], 0
    while ready:
        one = ready.pop()
        done += 1
        for gap in behind[one]:
            at[gap.after] = max(at[gap.after], at[one] + gap.least)
            waits[gap.after] -= 1
            if not waits[gap.after]:
                ready.append(gap.after)
    if done < count:
        raise ValueError("the gaps go round in a circle")
    return at


def _slack(gap: Gap, at: list[float]) -> float:
    return at[gap.after] - at[gap.before] - gap.least


def _tight_tree(count: int, edges: list[Gap], at: list[float]) -> set[int]:
    """Gaps without slack that hold everything together. Parts no gap joins get one more, as they stand."""
    of: list[list[int]] = [[] for _ in range(count)]
    for n, gap in enumerate(edges):
        of[gap.before].append(n)
        of[gap.after].append(n)
    inside, tree, border = {0}, set[int](), set(of[0])

    def take(n: int, one: int) -> None:
        tree.add(n)
        inside.add(one)
        border.update(of[one])

    while len(inside) < count:
        border = {n for n in border if (edges[n].before in inside) != (edges[n].after in inside)}
        if not border:
            apart = next(n for n in range(count) if n not in inside)
            edges.append(Gap(0, apart, at[apart] - at[0]))
            take(len(edges) - 1, apart)
            continue
        n = min(border, key=lambda n: (_slack(edges[n], at), n))
        gap = edges[n]
        slack, outer = _slack(gap, at), gap.after if gap.before in inside else gap.before
        if slack > 0:
            move = slack if gap.before in inside else -slack
            for one in inside:
                at[one] += move
        take(n, outer)
    return tree


def _improved(edges: list[Gap], tree: set[int], pull: list[float], at: list[float]) -> bool:
    """One step: the part of the tree that gains most by moving is moved until another gap holds it."""
    of: list[list[int]] = [[] for _ in at]
    for n in tree:
        of[edges[n].before].append(n)
        of[edges[n].after].append(n)
    order: list[int] = []
    up, first, seen, stack = [-1] * len(at), [0] * len(at), [False] * len(at), [0]
    while stack:
        one = stack.pop()
        seen[one] = True
        first[one] = len(order)
        order.append(one)
        for n in of[one]:
            other = edges[n].after if edges[n].before == one else edges[n].before
            if not seen[other]:
                up[other] = n
                stack.append(other)
    size, gain = [1] * len(at), list(pull)
    best, leaving, moved = -NEAR, -1, -1
    for one in reversed(order[1:]):
        gap = edges[up[one]]
        above = gap.before if gap.after == one else gap.after
        size[above] += size[one]
        gain[above] += gain[one]
        cost = gain[one] if gap.after == one else -gain[one]
        if cost < best:
            best, leaving, moved = cost, up[one], one
    if leaving < 0:
        return False
    start, end, forward = first[moved], first[moved] + size[moved], edges[leaving].after == moved
    room, entering = float("inf"), -1
    for n, gap in enumerate(edges):
        before, after = start <= first[gap.before] < end, start <= first[gap.after] < end
        if before != after and before == forward and (slack := _slack(gap, at)) < room - NEAR:
            room, entering = slack, n
    if entering < 0:
        return False
    for one in order[start:end]:
        at[one] += room if forward else -room
    tree.remove(leaving)
    tree.add(entering)
    return True
