"""Who sends what to whom: those who take part beside each other, what they send below each other in time."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise

from keystone.artifacts.diagrams.geometry import Edge, Node, Placed, Point, Rect
from keystone.artifacts.diagrams.simplex import Gap, solve

BESIDE, AFTER, BELOW_LABEL, LOOP = 24.0, 13.0, 3.5, 26.0
MANY = 9
"""With more messages than this, those who take part are named again at the end."""


def sequence(nodes: Sequence[Node], edges: Sequence[Edge]) -> Placed:
    """Where everything goes; `rails` are the lines of time below those who take part."""
    last = len(nodes)
    gaps = [Gap(n, n + 1, (a.across + b.across) / 2 + BESIDE, 1) for n, (a, b) in enumerate(pairwise(nodes))]
    gaps.append(Gap(last - 1, last, nodes[-1].across / 2, 1))
    for edge in edges:
        room = edge.label[0] if edge.label else 0.0
        first, second = sorted((edge.tail, edge.head))
        gaps.append(Gap(first, first + 1, LOOP + room + 12) if first == second else Gap(first, second, room + 22))
    at = [x + nodes[0].across / 2 for x in solve(last + 1, gaps)]
    tall = max(node.along for node in nodes)
    boxes = [Rect(x - n.across / 2, tall - n.along, n.across, n.along) for x, n in zip(at, nodes, strict=False)]
    y, paths, labels = tall + AFTER, list[list[Point]](), list[Rect | None]()
    for edge in edges:
        wide, high = edge.label or (0.0, 0.0)
        x, end = at[edge.tail], at[edge.head]
        if edge.tail == edge.head:
            deep = max(high, 14.0)
            labels.append(Rect(x + LOOP, y + (deep - high) / 2, wide, high))
            paths.append([(x, y), (x + LOOP - 6, y), (x + LOOP - 6, y + deep), (x, y + deep)])
            y += deep + AFTER
            continue
        labels.append(Rect((x + end - wide) / 2, y, wide, high))
        y += high + BELOW_LABEL
        paths.append([(x, y), (end, y)])
        y += AFTER
    made = Placed(boxes, paths, labels, width=at[last], height=y)
    made.rails = [[(at[n], tall), (at[n], y)] for n in range(last)]
    if len(edges) > MANY:
        made.feet = [Rect(r.x, y, r.width, r.height) for r in boxes]
        made.height = y + tall
    return made
