"""The levels of a graph: which box stands on which, and in what order, so that few lines cross (Sugiyama's method).
A line that passes a level, its label and the title of a group each have a place on a level like a box has, so nothing
can come to lie over them."""

from __future__ import annotations

from bisect import bisect_right, insort
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

from keystone.artifacts.diagrams.geometry import Edge, Node
from keystone.artifacts.diagrams.simplex import Gap, solve

Kind = Literal["boxes", "labels", "titles"]
SWEEPS = 16
LANE = 11.0
"""Between a box and a line that goes back up beside it."""


@dataclass
class Vertex:
    """Something with a place on a level: a box, a label, a title, or a line on its way."""

    level: int
    across: float = 0.0
    group: int | None = None
    node: int | None = None
    edge: int | None = None
    title: bool = False
    before: float = 0.0
    behind: float = 0.0
    """Room on the two sides of a box for the lines that go back."""


@dataclass
class Segment:
    """A line's way from one level to the next, from and to a port: how far from the middle it leaves and arrives."""

    edge: int
    upper: int
    lower: int
    upper_port: float = 0.0
    lower_port: float = 0.0


@dataclass
class Levels:
    kinds: list[Kind]
    vertices: list[Vertex] = field(default_factory=list)
    rows: list[list[int]] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    backward: set[int] = field(default_factory=set)
    """Lines that lead back to an earlier level."""
    spans: dict[int, tuple[int, int]] = field(default_factory=dict)
    """The first and the last level of each group."""
    chains: list[list[Segment]] = field(default_factory=list)
    """Each line's segments, from the upper level to the lower."""
    labels: dict[int, int] = field(default_factory=dict)
    """Of each line with a label, what holds its place."""
    crossings: int = 0


def backward(count: int, edges: Sequence[Edge]) -> set[int]:
    """The lines that close a circle, seen from where the reader starts: they are drawn as going back."""
    out: dict[int, list[int]] = defaultdict(list)
    entered = {e.head for e in edges}
    for at, edge in enumerate(edges):
        out[edge.tail].append(at)
    found: set[int] = set()
    state = [0] * count
    for start in sorted(range(count), key=lambda n: n in entered):
        stack = [(start, iter(out[start]))] if not state[start] else []
        state[start] = state[start] or 1
        while stack:
            one, left = stack[-1]
            n = next(left, None)
            if n is None:
                state[one] = 2
                stack.pop()
            elif state[head := edges[n].head] == 1:
                found.add(n)
            elif not state[head]:
                state[head] = 1
                stack.append((head, iter(out[head])))
    return found


def arrange(nodes: Sequence[Node], edges: Sequence[Edge], titles: Sequence[tuple[float, float]] | None) -> Levels:
    """Levels with everything on them, in order. `titles`: the groups' titles stand on a level of their own. A line that
    goes back does so on the right of its boxes, or on the left where it crosses fewer lines there."""
    back = backward(len(nodes), edges)
    best, left = _arranged(nodes, edges, titles, back, set()), set[int]()
    for n in sorted(back):
        if best.crossings and (other := _arranged(nodes, edges, titles, back, left | {n})).crossings < best.crossings:
            best = other
            left.add(n)
    return best


def _arranged(nodes: Sequence[Node], edges: Sequence[Edge], titles: Sequence[tuple[float, float]] | None,
              back: set[int], left: set[int]) -> Levels:
    ends = [(e.head, e.tail) if n in back else (e.tail, e.head) for n, e in enumerate(edges)]
    ranks = [round(r) for r in solve(len(nodes), [Gap(a, b, 1, 1) for a, b in ends])]
    made, level_of = _skeleton(nodes, edges, ends, ranks, back, titles)
    made.backward = back
    for n, node in enumerate(nodes):
        before, behind = (LANE * lanes + 3 if lanes else 0.0 for lanes in (
            sum(n in (edges[b].tail, edges[b].head) for b in those) for those in (left, back - left)))
        made.vertices.append(Vertex(level_of[ranks[n]], node.across, node.group, node=n, before=before, behind=behind))
    _titles(made, nodes, titles)
    _chains(made, nodes, edges, ends, left)
    for group, (first, last) in made.spans.items():
        there = {v.level for v in made.vertices if v.group == group}
        made.vertices += [Vertex(level, group=group) for level in range(first, last + 1) if level not in there]
    _order(made)
    _lanes(made, nodes)
    return made


def _skeleton(nodes: Sequence[Node], edges: Sequence[Edge], ends: list[tuple[int, int]], ranks: list[int],
              back: set[int], titles: Sequence[tuple[float, float]] | None) -> tuple[Levels, dict[int, int]]:
    """Which levels there are: one for each rank, before it one for titles and labels where there are any."""
    labelled = {ranks[ends[n][1]] - 1 if n in back else ranks[ends[n][0]] for n, e in enumerate(edges) if e.label}
    starts = {min(ranks[n] for n, node in enumerate(nodes) if node.group == g)
              for g in {node.group for node in nodes} if g is not None} if titles else set()
    kinds: list[Kind] = []
    level_of: dict[int, int] = {}
    for rank in range(max(ranks) + 1):
        kinds += ["titles"] if rank in starts else []
        level_of[rank] = len(kinds)
        kinds += ["boxes", "labels"] if rank in labelled else ["boxes"]
    return Levels(kinds), level_of


def _titles(made: Levels, nodes: Sequence[Node], titles: Sequence[tuple[float, float]] | None) -> None:
    for group in sorted({n.group for n in nodes if n.group is not None}):
        at = [v.level for v in made.vertices if v.group == group]
        first = min(at) - 1 if titles else min(at)
        made.spans[group] = (first, max(at))
        if titles:
            made.vertices.append(Vertex(first, titles[group][0], group, title=True))


def _chains(made: Levels, nodes: Sequence[Node], edges: Sequence[Edge], ends: list[tuple[int, int]],
            left: set[int]) -> None:
    for n, (edge, (upper, lower)) in enumerate(zip(edges, ends, strict=True)):
        turned = n in made.backward
        first, last = made.vertices[upper].level, made.vertices[lower].level
        way = range(first + 1, last)
        slots = [level for level in way if made.kinds[level] == "labels"]
        label_at = (slots[-1] if turned else slots[0]) if edge.label and slots else None
        ports = [0.0, 0.0]
        if turned:
            ports = [(nodes[node].across / 2 + LANE) * (-1 if n in left else 1) for node in (upper, lower)]
        chain = [upper]
        for level in way:
            wide = edge.label[0] if edge.label and level == label_at else edge.thick
            if level == label_at:
                made.labels[n] = len(made.vertices)
            chain.append(len(made.vertices))
            made.vertices.append(Vertex(level, wide, _group_on(made, nodes, upper, lower, level), edge=n))
        segments = [Segment(n, a, b) for a, b in pairwise([*chain, lower])]
        segments[0].upper_port, segments[-1].lower_port = ports
        made.chains.append(segments)
        made.segments += segments


def _lanes(made: Levels, nodes: Sequence[Node]) -> None:
    """Of the lines that go back beside a box, the one that goes on furthest out has the outer lane."""
    place = {one: n for row in made.rows for n, one in enumerate(row)}
    beside: dict[tuple[int, int], list[tuple[int, Segment, str]]] = defaultdict(list)
    for n in made.backward:
        first, last = made.chains[n][0], made.chains[n][-1]
        side = 1 if first.upper_port > 0 else -1
        beside[first.upper, side].append((side * place[first.lower], first, "upper_port"))
        beside[last.lower, side].append((side * place[last.upper], last, "lower_port"))
    for (box, side), lines in beside.items():
        for lane, (_, segment, port) in enumerate(sorted(lines, key=lambda line: line[0]), 1):
            setattr(segment, port, side * (nodes[box].across / 2 + LANE * lane))


def _group_on(made: Levels, nodes: Sequence[Node], upper: int, lower: int, level: int) -> int | None:
    """The group a line is in on its way: that of both its ends, or the one it leaves or has come into."""
    above, below = nodes[upper].group, nodes[lower].group
    if above is not None and (above == below or level <= made.spans[above][1]):
        return above
    return below if below is not None and level >= made.spans[below][0] else None


def _order(made: Levels) -> None:
    """Orders on the levels with few crossings: by the middle of what each thing is joined to, down and up again."""
    made.rows = [[] for _ in made.kinds]
    down: dict[int, list[Segment]] = defaultdict(list)
    up: dict[int, list[Segment]] = defaultdict(list)
    for segment in made.segments:
        down[segment.upper].append(segment)
        up[segment.lower].append(segment)
    seen: set[int] = set()
    for start in range(len(made.vertices)):
        if up[start]:
            continue
        stack = [start]
        while stack:
            if (one := stack.pop()) not in seen:
                seen.add(one)
                made.rows[made.vertices[one].level].append(one)
                stack += [s.lower for s in reversed(down[one])]
    made.rows = [_together(made, row, _places(row), _of_groups(made)) for row in made.rows]
    best, made.crossings = [list(row) for row in made.rows], _all_crossings(made)
    for sweep in range(SWEEPS):
        if not made.crossings:
            break
        groups = _of_groups(made)
        downward = sweep % 2 == 0
        for n in range(1, len(made.rows)) if downward else range(len(made.rows) - 2, -1, -1):
            fixed = _places(made.rows[n - 1 if downward else n + 1])
            key = _places(made.rows[n])
            for one in made.rows[n]:
                beside = ([fixed[s.upper] + _bit(s.upper_port) for s in up[one]] if downward
                          else [fixed[s.lower] + _bit(s.lower_port) for s in down[one]])
                if beside:
                    key[one] = sum(beside) / len(beside)
            made.rows[n] = _together(made, made.rows[n], key, groups)
        _exchange(made, up, down)
        if (crossings := _all_crossings(made)) < made.crossings:
            best, made.crossings = [list(row) for row in made.rows], crossings
    made.rows = best


def _bit(port: float) -> float:
    """A line beside a box stands between that box and the next."""
    return 1e-3 * ((port > 0) - (port < 0))


def _places(row: list[int]) -> dict[int, float]:
    """Places on levels of any length, comparable: from 0 to 1."""
    return {one: (n + 0.5) / len(row) for n, one in enumerate(row)}


def _of_groups(made: Levels) -> dict[int, float]:
    """Where each group stands on the whole. Groups keep that order on every level, or they could not be boxes."""
    at: dict[int, list[float]] = defaultdict(list)
    for row in made.rows:
        for one, place in _places(row).items():
            if (group := made.vertices[one].group) is not None:
                at[group].append(place)
    return {group: sum(places) / len(places) for group, places in at.items()}


def _together(made: Levels, row: list[int], key: dict[int, float], groups: dict[int, float]) -> list[int]:
    """A level by `key`, what is in one group side by side, its title first."""
    blocks: dict[int, list[int]] = defaultdict(list)
    for one in row:
        group = made.vertices[one].group
        blocks[-1 - one if group is None else group].append(one)
    for block in blocks.values():
        block.sort(key=lambda one: (not made.vertices[one].title, key[one]))
    order = sorted(blocks, key=lambda b: sum(key[one] for one in blocks[b]) / len(blocks[b]))
    in_order = iter(sorted((b for b in order if b >= 0), key=lambda g: (groups.get(g, 0.0), g)))
    return [one for b in order for one in blocks[next(in_order) if b >= 0 else b]]


def _exchange(made: Levels, up: dict[int, list[Segment]], down: dict[int, list[Segment]]) -> None:
    """Neighbours change places where fewer lines cross then."""
    place = {one: n + 0.0 for row in made.rows for n, one in enumerate(row)}

    def crossed(a: int, b: int) -> int:
        """Crossings of the lines of two neighbours with `a` before `b`."""
        total = 0
        for joined, other in ((up, "upper"), (down, "lower")):
            ends = [[place[getattr(s, other)] + _bit(getattr(s, f"{other}_port")) for s in joined[one]]
                    for one in (a, b)]
            total += sum(x > y for x in ends[0] for y in ends[1])
        return total

    for _ in range(8):
        changed = False
        for row in made.rows:
            for n in range(len(row) - 1):
                a, b = row[n], row[n + 1]
                if (made.vertices[a].group == made.vertices[b].group and not made.vertices[a].title
                        and crossed(b, a) < crossed(a, b)):
                    row[n], row[n + 1] = b, a
                    place[a], place[b] = place[b], place[a]
                    changed = True
        if not changed:
            return


def _all_crossings(made: Levels) -> int:
    place = {one: float(n) for row in made.rows for n, one in enumerate(row)}
    between: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for s in made.segments:
        between[made.vertices[s.upper].level].append((place[s.upper] + _bit(s.upper_port),
                                                      place[s.lower] + _bit(s.lower_port)))
    total = 0
    for pairs in between.values():
        passed: list[float] = []
        for _, low in sorted(pairs):
            total += len(passed) - bisect_right(passed, low)
            insort(passed, low)
    return total
