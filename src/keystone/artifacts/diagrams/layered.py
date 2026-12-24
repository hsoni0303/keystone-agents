"""A graph on levels: boxes placed so that lines are short and mostly straight, lines led round everything else. Works
from the top down; `Placed.turned` makes it run from left to right."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise

from keystone.artifacts.diagrams.geometry import Edge, Node, Placed, Point, Rect
from keystone.artifacts.diagrams.levels import LANE, Levels, Segment, Vertex, arrange
from keystone.artifacts.diagrams.simplex import Gap, solve

BESIDE, CLOSE = 22.0, 12.0
"""Between two boxes of a level; between lines and labels."""
PAD = 11.0
"""Inside the border of a group."""
TRACK = 9.0
"""Between two lines that run side by side."""
STEP = 14.0
"""A step to the side that is smaller than this looks like a mistake."""
ARROW_ROOM = 15.0
BETWEEN = {("boxes", "boxes"): 30.0, ("boxes", "labels"): 9.0, ("labels", "boxes"): 18.0, ("boxes", "titles"): 16.0,
           ("labels", "titles"): 8.0, ("titles", "boxes"): 8.0}
SAME = 0.01


@dataclass(frozen=True)
class Style:
    bands: float | None = None
    """How long the way between two levels is for lines as wide as a figure; None: thin lines with corners."""
    straight: float = 0.0
    """The part of it that stays straight, for what is written there."""
    slot: float = 0.0
    """The least room a band has at a box."""


def layered(nodes: Sequence[Node], edges: Sequence[Edge], titles: Sequence[tuple[float, float]] = (), *,
            sideways: bool = False, style: Style | None = None) -> Placed:
    """Where everything goes. `sideways`: it will be turned, so a group's title stands at the side of its levels.
    Everything must be joined, by lines or by groups."""
    style = style or Style()
    levels = arrange(nodes, edges, None if sideways else titles)
    if style.bands is not None:
        _slots(levels, edges, style.slot)
    across, borders = _across(levels, titles if sideways else ())
    if style.bands is None:
        _straightened(levels, nodes, across)
    heights = [max((nodes[v.node].along for v in levels.vertices if v.level == n and v.node is not None), default=0.0)
               for n in range(len(levels.kinds))]
    for n, kind in enumerate(levels.kinds):
        if kind == "labels":
            heights[n] = max(e.label[1] for e in edges if e.label)
        elif kind == "titles":
            heights[n] = max(t[1] for t in titles)
    tops, bends = _along(levels, across, heights, style)
    return _placed(levels, nodes, edges, titles, sideways, across, borders, heights, tops, bends, style)


def _slots(levels: Levels, edges: Sequence[Edge], least: float) -> None:
    """Bands leave and enter a box side by side, in the order of where they go and come from."""
    place = {one: n for row in levels.rows for n, one in enumerate(row)}
    for side, other in (("upper", "lower"), ("lower", "upper")):
        at: dict[int, list[Segment]] = defaultdict(list)
        for segment in levels.segments:
            if levels.vertices[one := getattr(segment, side)].node is not None:
                at[one].append(segment)
        for together in at.values():
            together.sort(key=lambda s: place[getattr(s, other)])
            wide = [max(edges[s.edge].thick, least) for s in together]
            start = -sum(wide) / 2
            for segment, room in zip(together, wide, strict=True):
                setattr(segment, f"{side}_port", start + room / 2)
                start += room


def _apart(a: Vertex, b: Vertex) -> float:
    boxes = (a.node is not None) + (b.node is not None)
    return BESIDE if boxes == 2 else CLOSE


def _across(levels: Levels, side_titles: Sequence[tuple[float, float]]) -> tuple[list[float], dict[int, tuple[float,
                                                                                                             float]]]:
    """Each vertex's middle on its level, and the borders of the groups."""
    vertices = levels.vertices
    count = len(vertices)
    border = {group: (count + 2 * n, count + 2 * n + 1) for n, group in enumerate(levels.spans)}
    count += 2 * len(border)
    gaps = [Gap(low, high, 1, 0.5) for low, high in border.values()]
    for row in levels.rows:
        for a, b in pairwise([None, *row, None]):
            one, two = vertices[a] if a is not None else None, vertices[b] if b is not None else None
            left = one.group if one else None
            right = two.group if two else None
            if one and two and a is not None and b is not None and left == right:
                gaps.append(Gap(a, b, (one.across + two.across) / 2 + one.behind + two.before + _apart(one, two)))
                continue
            before = after = None
            if one and a is not None:
                before = (a, one.across / 2 + one.behind)
                if left is not None:
                    gaps.append(Gap(a, border[left][1], before[1] + PAD))
                    before = (border[left][1], 0.0)
            if two and b is not None:
                after = (b, two.across / 2 + two.before)
                if right is not None:
                    pad = PAD + (side_titles[right][0] if side_titles else 0.0)
                    gaps.append(Gap(border[right][0], b, after[1] + pad, 4.0 if two.title else 0.0))
                    after = (border[right][0], 0.0)
            if before and after:
                gaps.append(Gap(before[0], after[0], before[1] + after[1] + (BESIDE if left is not None or right
                                                                             is not None else CLOSE)))
    first: set[int] = set()
    for segment in levels.segments:
        upper, lower = vertices[segment.upper], vertices[segment.lower]
        boxes = (upper.node is not None) + (lower.node is not None)
        weight = {0: 8.0, 1: 2.0, 2: 1.0}[boxes]
        if upper.node is not None and segment.upper not in first:
            first.add(segment.upper)
            weight *= 1.25  # the first line of a box goes on straight where only one can
        gaps += [Gap(count, segment.upper, -segment.upper_port, weight),
                 Gap(count, segment.lower, -segment.lower_port, weight)]
        count += 1
    at = solve(count, gaps)
    return at[:len(vertices)], {group: (at[low], at[high]) for group, (low, high) in border.items()}


def _straightened(levels: Levels, nodes: Sequence[Node], across: list[float]) -> None:
    """A line that nearly runs straight arrives a little beside the middle of its box instead of making a small step,
    or, where it goes back beside the box, a little nearer or further from it."""
    for side, other in (("lower", "upper"), ("upper", "lower")):
        at: dict[tuple[int, int], list[Segment]] = defaultdict(list)
        for segment in levels.segments:
            port = getattr(segment, f"{side}_port")
            at[getattr(segment, side), (port > 0) - (port < 0)].append(segment)
        for (one, beside), together in at.items():
            node, segment = levels.vertices[one].node, together[0]
            if node is None or len(together) > 1 or (nodes[node].pointed and not beside):
                continue
            off = across[getattr(segment, other)] + getattr(segment, f"{other}_port") - across[one]
            if beside:
                near = abs(off - getattr(segment, f"{side}_port")) < LANE / 3
            else:
                near = abs(off) < min(STEP, nodes[node].across / 4)
            if near:
                setattr(segment, f"{side}_port", off)


@dataclass
class _Net:
    """Lines that leave one port, or arrive at one, and share their way."""

    tops: set[float]
    bottoms: set[float]
    segments: list[Segment]

    @property
    def low(self) -> float:
        return min(self.tops | self.bottoms)

    @property
    def high(self) -> float:
        return max(self.tops | self.bottoms)

    def beside(self, other: _Net) -> bool:
        return self.low < other.high + TRACK and other.low < self.high + TRACK

    def over(self, other: _Net) -> int:
        """How bad it is for this one to run above the other: lines that cross, and far worse, lines that cover."""
        cross = sum(self.low + SAME < x < self.high - SAME for x in other.tops)
        cross += sum(other.low + SAME < x < other.high - SAME for x in self.bottoms)
        return cross + 100 * sum(abs(x - y) < TRACK / 2 for x in other.tops for y in self.bottoms)


def _tracks(segments: list[Segment], across: list[float]) -> tuple[dict[int, int], int, set[int]]:
    """On which track each line of one gap runs across, how many tracks there are, and which lines can only slant."""
    leaving: dict[tuple[int, float], list[Segment]] = defaultdict(list)
    for s in segments:
        leaving[s.upper, s.upper_port].append(s)
    joined: dict[tuple[int, float], list[Segment]] = defaultdict(list)
    alone = [group[0] for group in leaving.values() if len(group) == 1]
    for s in alone:
        joined[s.lower, s.lower_port].append(s)
    nets = []
    for group in [*(g for g in leaving.values() if len(g) > 1), *joined.values()]:
        net = _Net({across[s.upper] + s.upper_port for s in group}, {across[s.lower] + s.lower_port for s in group},
                   group)
        if net.high - net.low > SAME:
            nets.append(net)
    nets.sort(key=lambda net: (net.low, net.high))
    for _ in range(len(nets)):
        changed = False
        for n in range(len(nets) - 1):
            a, b = nets[n], nets[n + 1]
            if a.beside(b) and b.over(a) < a.over(b):
                nets[n], nets[n + 1] = b, a
                changed = True
        if not changed:
            break
    track: list[int] = []
    slanted: set[int] = set()
    for n, net in enumerate(nets):
        over = [m for m in range(n) if nets[m].beside(net)]
        track.append(max((track[m] + 1 for m in over), default=0))
        if any(nets[m].over(net) >= 100 for m in over):
            slanted |= {id(s) for s in net.segments}
    return ({id(s): at for net, at in zip(nets, track, strict=True) for s in net.segments}, max(track, default=-1) + 1,
            slanted)


def _along(levels: Levels, across: list[float], heights: list[float], style: Style) -> tuple[list[float],
                                                                                             dict[int, list[Point]]]:
    """Where each level begins, and the corners of each segment between two of them."""
    between: dict[int, list[Segment]] = defaultdict(list)
    for s in levels.segments:
        between[levels.vertices[s.upper].level].append(s)
    starts = {first for first, _ in levels.spans.values()}
    ends = {last for _, last in levels.spans.values()}
    tops = [PAD if 0 in starts else 0.0]
    bends: dict[int, list[Point]] = {}
    for n in range(len(levels.kinds) - 1):
        top = tops[-1] + heights[n] + (PAD if n in ends else 0.0)
        track, count, slanted = ({}, 0, set()) if style.bands is not None else _tracks(between[n], across)
        lead = ARROW_ROOM if levels.kinds[n + 1] == "boxes" else TRACK / 2
        room = style.bands if style.bands is not None else max(
            BETWEEN.get((levels.kinds[n], levels.kinds[n + 1]), 12.0), TRACK / 2 + (count - 1) * TRACK + lead)
        spare = (room - (count - 1) * TRACK - TRACK / 2 - lead) / 2 if count else 0.0
        for s in between[n]:
            x, end = across[s.upper] + s.upper_port, across[s.lower] + s.lower_port
            if style.bands is not None:
                bends[id(s)] = [(x, top + style.straight), (end, top + room)]
            elif id(s) in slanted:
                bends[id(s)] = [(x, top), (end, top + room - lead)]
            elif id(s) in track:
                y = top + TRACK / 2 + spare + track[id(s)] * TRACK
                bends[id(s)] = [(x, y), (end, y)]
            else:
                bends[id(s)] = []
        tops.append(top + room + (PAD if n + 1 in starts else 0.0))
    return tops, bends


def _placed(levels: Levels, nodes: Sequence[Node], edges: Sequence[Edge], titles: Sequence[tuple[float, float]],
            sideways: bool, across: list[float], borders: dict[int, tuple[float, float]], heights: list[float],
            tops: list[float], bends: dict[int, list[Point]], style: Style) -> Placed:
    boxes: list[Rect] = [Rect(0, 0, 0, 0)] * len(nodes)
    for x, v in zip(across, levels.vertices, strict=True):
        if v.node is not None:
            node = nodes[v.node]
            boxes[v.node] = Rect(x - node.across / 2, tops[v.level] + (heights[v.level] - node.along) / 2, node.across,
                                 node.along)
    paths, labels = [], []
    beside = _beside(levels, nodes, boxes)
    for n, edge in enumerate(edges):
        chain = levels.chains[n]
        points = [bend for s in chain for bend in bends[id(s)]]
        upper, lower = chain[0], chain[-1]
        start = (across[upper.upper] + upper.upper_port, across[lower.lower] + lower.lower_port)
        if n in levels.backward:
            leaves, arrives = beside[n]
            tail, head = (box.x if upper.upper_port < 0 else box.right
                          for box in (boxes[edge.tail], boxes[edge.head]))
            points = [(tail, leaves), (start[1], leaves), *reversed(points), (start[0], arrives), (head, arrives)]
        else:
            points = [(start[0], boxes[edge.tail].bottom), *points, (start[1], boxes[edge.head].y)]
        paths.append(points if style.bands is not None else _clean(points))
        on = levels.labels.get(n)
        level = levels.vertices[on].level if on is not None else 0
        labels.append(Rect(across[on] - edge.label[0] / 2, tops[level] + (heights[level] - edge.label[1]) / 2,
                           *edge.label) if edge.label and on is not None else None)
    made = Placed(boxes, paths, labels, crossings=levels.crossings)
    for group, (low, high) in borders.items():
        first, last = levels.spans[group]
        frame = Rect(low, tops[first] - PAD, high - low, tops[last] + heights[last] - tops[first] + 2 * PAD)
        wide, tall = titles[group]
        made.groups.append(frame)
        made.titles.append(Rect(frame.x + PAD / 2, frame.y + PAD, wide, tall) if sideways else
                           Rect(frame.x + PAD, tops[first] + (heights[first] - tall) / 2, wide, tall))
    return _trimmed(made)


def _beside(levels: Levels, nodes: Sequence[Node], boxes: list[Rect]) -> dict[int, tuple[float, float]]:
    """At what height each line that goes back leaves the side of its box and arrives at another. Those that leave go
    up and stand above those that arrive from below, and the inner lane never lies in the way of the outer."""
    leaving: dict[tuple[int, bool], list[tuple[float, int]]] = defaultdict(list)
    arriving: dict[tuple[int, bool], list[tuple[float, int]]] = defaultdict(list)
    for n in levels.backward:
        first, last = levels.chains[n][0], levels.chains[n][-1]
        arriving[first.upper, first.upper_port < 0].append((abs(first.upper_port), n))
        leaving[last.lower, last.lower_port < 0].append((abs(last.lower_port), n))
    at: dict[int, list[float]] = {n: [0.0, 0.0] for n in levels.backward}
    for side in leaving.keys() | arriving.keys():
        box, count = side[0], len(leaving[side]) + len(arriving[side])
        step = 0.0 if nodes[box].pointed else min(LANE, (boxes[box].height - 10) / max(count - 1, 1))
        order = [(n, 0) for _, n in sorted(leaving[side])] + [(n, 1) for _, n in sorted(arriving[side], reverse=True)]
        for place, (n, end) in enumerate(order):
            at[n][end] = boxes[box].middle[1] + (place - (count - 1) / 2) * step
    return {n: (leaves, arrives) for n, (leaves, arrives) in at.items()}


def _clean(points: list[Point]) -> list[Point]:
    """The corners only: no point on a straight line."""
    kept: list[Point] = []
    for point in points:
        if kept and abs(kept[-1][0] - point[0]) < SAME and abs(kept[-1][1] - point[1]) < SAME:
            continue
        while len(kept) > 1 and any(abs(kept[-2][i] - kept[-1][i]) < SAME and abs(kept[-1][i] - point[i]) < SAME
                                    for i in (0, 1)):
            kept.pop()
        kept.append(point)
    return kept


def _trimmed(made: Placed) -> Placed:
    """The drawing from its own corner, and its size."""
    rects = [*made.nodes, *made.groups, *(r for r in made.labels if r)]
    points = [p for path in made.paths for p in path]
    x, y = min([r.x for r in rects] + [p[0] for p in points]), min([r.y for r in rects] + [p[1] for p in points])
    made.width = max([r.right for r in rects] + [p[0] for p in points]) - x
    made.height = max([r.bottom for r in rects] + [p[1] for p in points]) - y
    return made.moved(-x, -y)
