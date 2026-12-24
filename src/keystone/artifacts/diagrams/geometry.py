"""Boxes, lines and labels on a plane, y downwards: what a layout works out and what draws it."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import combinations, pairwise

Point = tuple[float, float]


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def middle(self) -> Point:
        return self.x + self.width / 2, self.y + self.height / 2

    def meets(self, other: Rect, apart: float = 0.0) -> bool:
        return (self.x < other.right + apart and other.x < self.right + apart
                and self.y < other.bottom + apart and other.y < self.bottom + apart)

    def turned(self) -> Rect:
        return Rect(self.y, self.x, self.height, self.width)

    def mirrored(self, width: float) -> Rect:
        return Rect(width - self.right, self.y, self.width, self.height)

    def moved(self, x: float, y: float) -> Rect:
        return Rect(self.x + x, self.y + y, self.width, self.height)


@dataclass
class Node:
    """A box to be placed. `across` is its size along a level, `along` its size from level to level."""

    across: float
    along: float
    group: int | None = None
    pointed: bool = False
    """A decision: its sides are corners."""


@dataclass
class Edge:
    tail: int
    head: int
    label: tuple[float, float] | None = None
    """Its label's size, across and along."""
    thick: float = 0.0


@dataclass
class Placed:
    """Where everything is. Everything has the place in its list that it had in the question."""

    nodes: list[Rect]
    paths: list[list[Point]]
    """The corners of each line, from its start to its end."""
    labels: list[Rect | None]
    groups: list[Rect] = field(default_factory=list)
    titles: list[Rect] = field(default_factory=list)
    """Of the groups."""
    rails: list[list[Point]] = field(default_factory=list)
    """Lines of time, below those who take part in a sequence."""
    feet: list[Rect] = field(default_factory=list)
    """The boxes once more at the end of their rails."""
    width: float = 0.0
    height: float = 0.0
    crossings: int = 0

    def _changed(self, rect: Callable[[Rect], Rect], point: Callable[[Point], Point], width: float,
                 height: float) -> Placed:
        def rects(those: list[Rect]) -> list[Rect]:
            return [rect(r) for r in those]

        def lines(those: list[list[Point]]) -> list[list[Point]]:
            return [[point(p) for p in line] for line in those]

        return Placed(rects(self.nodes), lines(self.paths), [rect(r) if r else None for r in self.labels],
                      rects(self.groups), rects(self.titles), lines(self.rails), rects(self.feet), width, height,
                      self.crossings)

    def turned(self) -> Placed:
        """Levels from left to right instead of from the top down."""
        return self._changed(Rect.turned, lambda p: (p[1], p[0]), self.height, self.width)

    def mirrored(self) -> Placed:
        """For readers who start at the right."""
        return self._changed(lambda r: r.mirrored(self.width), lambda p: (self.width - p[0], p[1]), self.width,
                             self.height)

    def moved(self, x: float, y: float) -> Placed:
        return self._changed(lambda r: r.moved(x, y), lambda p: (p[0] + x, p[1] + y), self.width, self.height)


def _crosses(a: Point, b: Point, rect: Rect) -> bool:
    """Whether a straight line runs through the inside of a box."""
    low, high = 0.0, 1.0
    for start, end, least, most in ((a[0], b[0], rect.x, rect.right), (a[1], b[1], rect.y, rect.bottom)):
        if abs(end - start) < 1e-9:
            if not least < start < most:
                return False
            continue
        near, far = sorted(((least - start) / (end - start), (most - start) / (end - start)))
        low, high = max(low, near), min(high, far)
    return low < high - 1e-9


def _covers(one: tuple[Point, Point], other: tuple[Point, Point]) -> bool:
    """Whether two level or upright lines run over each other for a while."""
    for across, along in ((0, 1), (1, 0)):
        ends = [p[across] for p in (*one, *other)]
        if max(ends) - min(ends) < 1.0:
            (a, b), (c, d) = (sorted(p[along] for p in line) for line in (one, other))
            return min(b, d) - max(a, c) > 1.0
    return False


def faults(placed: Placed, edges: Sequence[Edge], inset: float = 0.5) -> Iterator[str]:
    """What no reader should see: one thing over another, or outside the drawing. A layout has none; this proves it."""
    boxes = [*((f"box {n}", r) for n, r in enumerate(placed.nodes)),
             *((f"label {n}", r) for n, r in enumerate(placed.labels) if r),
             *((f"title {n}", r) for n, r in enumerate(placed.titles))]
    yield from (f"{one} lies over {other}" for (one, a), (other, b) in combinations(boxes, 2) if a.meets(b, -inset))
    if any(a.meets(b, -inset) for a, b in combinations(placed.groups, 2)):
        yield "two groups lie over each other"
    page = Rect(0, 0, placed.width, placed.height)
    for one, a in [*boxes, *((f"group {n}", r) for n, r in enumerate(placed.groups)),
                   *((f"line {n}", Rect(*p, 0, 0)) for n, path in enumerate(placed.paths) for p in path)]:
        if (a.x < page.x - inset or a.y < page.y - inset or a.right > page.right + inset
                or a.bottom > page.bottom + inset):
            yield f"{one} is outside"
    yield from _lines_over(placed, edges, boxes, inset)


def _lines_over(placed: Placed, edges: Sequence[Edge], boxes: list[tuple[str, Rect]], inset: float) -> Iterator[str]:
    """Lines through something that is not theirs, and lines that cover each other."""
    for n, path in enumerate(placed.paths):
        for name, r in boxes:
            small = Rect(r.x + inset, r.y + inset, r.width - 2 * inset, r.height - 2 * inset)
            if name != f"label {n}" and any(_crosses(a, b, small) for a, b in pairwise(path)):
                yield f"line {n} runs through {name}"
    for (n, first), (m, second) in combinations(enumerate(placed.paths), 2):
        shared = {edges[n].tail, edges[n].head} & {edges[m].tail, edges[m].head}
        if not shared and any(_covers(a, b) for a in pairwise(first) for b in pairwise(second)):
            yield f"lines {n} and {m} run over each other"
