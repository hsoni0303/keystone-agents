"""Trees: each box in the middle above those under it, the parts as close together as they go."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from keystone.artifacts.diagrams.geometry import Edge, Node, Placed, Point, Rect

DOWN, BESIDE, STACKED, INDENT, SPINE = 30.0, 14.0, 9.0, 26.0, 12.0


def tree(nodes: Sequence[Node], edges: Sequence[Edge], *, stacked: bool = False, down: float = DOWN,
         beside: float = BESIDE) -> Placed:
    """Where everything goes. `stacked`: those with nobody under them stand below each other, which takes less width."""
    under: dict[int, list[int]] = defaultdict(list)
    for edge in edges:
        under[edge.tail].append(edge.head)
    roots = [n for n in range(len(nodes)) if n not in {edge.head for edge in edges}]
    columns = {n for n, below in under.items() if stacked and len(below) > 1 and not any(under.get(b) for b in below)}
    tall: dict[int, float] = defaultdict(float)
    tops: dict[int, float] = {0: 0.0}

    def measure(one: int, depth: int) -> None:
        tall[depth] = max(tall[depth], nodes[one].along)
        if one not in columns:
            for child in under.get(one, []):
                measure(child, depth + 1)

    for root in roots:
        measure(root, 0)
    for depth in range(len(nodes)):
        tops[depth + 1] = tops[depth] + tall[depth] + down

    def place(one: int, depth: int) -> dict[int, Rect]:
        node, top = nodes[one], tops[depth]
        if one in columns:
            made = {one: Rect(0, top, node.across, node.along)}
            y = top + node.along + STACKED * 1.4
            for child in under[one]:
                made[child] = Rect(INDENT, y, nodes[child].across, nodes[child].along)
                y += nodes[child].along + STACKED
            return made
        below = under.get(one, [])
        made = _side_by_side([place(b, depth + 1) for b in below], beside, down)
        middle = (made[below[0]].middle[0] + made[below[-1]].middle[0]) / 2 if below else 0.0
        return {**made, one: Rect(middle - node.across / 2, top, node.across, node.along)}

    where = _side_by_side([place(root, 0) for root in roots], beside * 2, down)
    left = min(r.x for r in where.values())
    boxes = [where[n].moved(-left, 0) for n in range(len(nodes))]
    return Placed(boxes, [_line(boxes[e.tail], boxes[e.head], down, e.tail in columns) for e in edges],
                  [None] * len(edges), width=max(r.right for r in boxes), height=max(r.bottom for r in boxes))


def _side_by_side(parts: list[dict[int, Rect]], beside: float, down: float) -> dict[int, Rect]:
    """Parts moved to the right until none is over another, also not where one reaches further down."""
    made: dict[int, Rect] = {}
    for part in parts:
        move = max((there.right + beside - r.x for there in made.values() for r in part.values()
                    if there.y < r.bottom + down and r.y < there.bottom + down), default=0.0)
        made |= {n: r.moved(move, 0) for n, r in part.items()}
    return made


def _line(upper: Rect, lower: Rect, down: float, stacked: bool) -> list[Point]:
    if stacked:
        x = upper.x + SPINE
        return [(x, upper.bottom), (x, lower.middle[1]), (lower.x, lower.middle[1])]
    x, end, turn = upper.middle[0], lower.middle[0], lower.y - down / 2
    if abs(x - end) < 0.01:
        return [(x, upper.bottom), (end, lower.y)]
    return [(x, upper.bottom), (x, turn), (end, turn), (end, lower.y)]
