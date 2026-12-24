"""Which way of laying a diagram out is read best in the room there is: each is tried, checked, and the largest kept."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from keystone.artifacts.canvas import SMALL, TEXT
from keystone.artifacts.config import Theme
from keystone.artifacts.diagrams.diagram import Box, Diagram
from keystone.artifacts.diagrams.geometry import Edge, Node, Placed, Rect, faults
from keystone.artifacts.diagrams.layered import CLOSE, Style, layered
from keystone.artifacts.diagrams.sequences import sequence
from keystone.artifacts.diagrams.trees import tree
from keystone.artifacts.diagrams.words import Words, worded
from keystone.artifacts.fonts import Font, font_for
from keystone.artifacts.kinds import ArtifactError
from keystone.artifacts.scripts import from_the_right

LEAST_WIDE, LEAST_HIGH, ASIDE, ABOVE = 58.0, 27.0, 10.0, 7.0
"""Of a box: its least size, and the room round its words."""
LID = 6.0
"""Of a store: how high its round top is."""
LABEL_WIDE, GROUPS_APART = 92.0, 20.0
BANDS_HIGH, BAND_WAY, BAND_SLOT = 230.0, 62.0, 12.0
"""Amounts: how high the largest level is, how long a band bends, and the least room for a band and its figure."""


@dataclass(frozen=True)
class Room:
    """What a diagram may take up, and how it is shown there."""

    width: float
    height: float
    least: float = 0.7
    """The smallest it may be drawn: its text is hard to read below that."""
    most: float = 1.0


PAGE = Room(500.0, 560.0)


@dataclass
class Fitted:
    """A diagram laid out: where everything is, with what words, and how large it is drawn."""

    placed: Placed
    texts: list[Words]
    details: list[Words | None]
    labels: list[Words | None]
    titles: list[Words]
    scale: float
    thick: list[float]
    from_right: bool = False
    sideways: bool = False


@dataclass(frozen=True)
class _Way:
    """One way to lay it out: how wide its words may be, and which way it runs."""

    wide: float
    sideways: bool = False
    stacked: bool = False


WAYS = {
    "flow": (_Way(120), _Way(104, sideways=True), _Way(88), _Way(80, sideways=True)),
    "tree": (_Way(112), _Way(104, stacked=True), _Way(80), _Way(120, sideways=True), _Way(80, stacked=True)),
    "sequence": (_Way(120), _Way(84)),
    "amounts": (_Way(118, sideways=True), _Way(84, sideways=True)),
}


def fitted(diagram: Diagram, theme: Theme, room: Room, font: Font | None = None) -> Fitted:
    """The diagram laid out as large as the room allows. Raises when it could not be read there."""
    font = font or font_for(diagram.texts(), theme)[0]
    best: Fitted | None = None
    for way in WAYS[diagram.form]:
        made = _laid(diagram, font, way, room)
        made.scale = min(room.most, room.width / made.placed.width, room.height / made.placed.height)
        if (best is None or made.scale > best.scale * 1.08) and not list(faults(made.placed, _edges(diagram, made))):
            best = made
    if best is None or best.scale < room.least:
        raise ArtifactError(_too_large(diagram, best), fix=(
            "draw fewer boxes, say less in each, or make two diagrams: one of the whole, one of a part"))
    if best.placed.crossings > max(8, len(diagram.links)):
        raise ArtifactError(f"its lines cross {best.placed.crossings} times, which nobody can follow", fix=(
            "leave out links that others imply, or draw one part of it"))
    best.from_right = sum(from_the_right(box.text) for box in diagram.boxes) * 2 > len(diagram.boxes)
    if best.from_right:
        best.placed = best.placed.mirrored()
    return best


def _too_large(diagram: Diagram, best: Fitted | None) -> str:
    size = f"{len(diagram.boxes)} boxes with these words are more than fit"
    if best is None:
        return size
    return f"{size}: they would be drawn at {best.scale:.0%} of their size and be too small to read"


def _edges(diagram: Diagram, made: Fitted) -> list[Edge]:
    return [Edge(link.start, link.end, (words.width, words.height) if words else None, thick)
            for link, words, thick in zip(diagram.links, made.labels, made.thick, strict=True)]


def _laid(diagram: Diagram, font: Font, way: _Way, room: Room) -> Fitted:
    texts = [worded(font, box.text, TEXT, way.wide * (0.72 if box.shape == "decision" else 1), bold=False)
             for box in diagram.boxes]
    details = [worded(font, box.detail, SMALL, way.wide) if box.detail else None for box in diagram.boxes]
    labels = [worded(font, link.text, SMALL, LABEL_WIDE * (1.6 if diagram.form == "sequence" else 1))
              if link.text else None for link in diagram.links]
    titles = [worded(font, title, SMALL, way.wide * 1.4, bold=True) for title in diagram.groups]
    made = Fitted(Placed([], [], []), texts, details, labels, titles, 1.0, [0.0] * len(diagram.links),
                  sideways=way.sideways)
    nodes = [_size(box, text, detail) for box, text, detail in zip(diagram.boxes, texts, details, strict=True)]
    steps = [n for n, box in zip(nodes, diagram.boxes, strict=True) if box.shape == "step"]
    for node in steps:
        node.across = max(n.across for n in steps)
        node.along = max(n.along for n in steps) if diagram.form == "sequence" else node.along
    if diagram.form == "sequence":
        made.placed = sequence(nodes, _edges(diagram, made))
    elif diagram.form == "tree":
        made.placed = _tree(nodes, _edges(diagram, made), way)
    elif diagram.form == "amounts":
        made.placed = _amounts(diagram, nodes, made, room)
    else:
        made.placed = _flow(nodes, _edges(diagram, made), titles, way, room)
    return made


def _size(box: Box, text: Words, detail: Words | None) -> Node:
    """How large a box is for its words, `across` its width."""
    wide, high = max(text.width, detail.width if detail else 0.0), text.height + (detail.height + 1 if detail else 0.0)
    if box.shape == "decision":
        return Node((wide + 8) * 1.8, (high + 3) * 2.25, box.group, pointed=True)
    aside = ASIDE + (5.0 if box.shape == "end" else 0.0)
    return Node(max(wide + 2 * aside, LEAST_WIDE), max(high + 2 * ABOVE, LEAST_HIGH)
                + (LID * 1.5 if box.shape == "store" else 0.0), box.group)


def _turned(nodes: Iterable[Node]) -> list[Node]:
    return [replace(node, across=node.along, along=node.across) for node in nodes]


def _tree(nodes: list[Node], edges: list[Edge], way: _Way) -> Placed:
    if way.sideways:
        return tree(_turned(nodes), edges, down=26, beside=8).turned()
    return tree(nodes, edges, stacked=way.stacked)


def _flow(nodes: list[Node], edges: list[Edge], titles: Sequence[Words], way: _Way, room: Room) -> Placed:
    """Each part that nothing joins to the others laid out for itself, and the parts put beside or below each other."""
    parts = []
    for those in _parts(nodes, edges):
        lines, joined = _within(edges, those)
        groups = sorted({g for n in those if (g := nodes[n].group) is not None})
        own = [replace(nodes[n], group=groups.index(g) if (g := nodes[n].group) is not None else None) for n in those]
        sizes = [(titles[g].width, titles[g].height) for g in groups]
        if way.sideways:
            joined = [replace(e, label=(e.label[1], e.label[0]) if e.label else None) for e in joined]
            made = layered(_turned(own), joined, [(high, wide) for wide, high in sizes], sideways=True).turned()
        else:
            made = layered(own, joined, sizes)
        parts.append((made, those, lines, groups))
    return _together(parts, len(nodes), len(edges), len(titles), room)


def _parts(nodes: Sequence[Node], edges: Sequence[Edge]) -> list[list[int]]:
    """The boxes in parts that nothing joins: neither a line nor a group."""
    part = list(range(len(nodes)))

    def root(n: int) -> int:
        while part[n] != n:
            n = part[n]
        return n

    first: dict[int, int] = {}
    pairs = [(e.tail, e.head) for e in edges]
    pairs += [(first.setdefault(g, n), n) for n, node in enumerate(nodes) if (g := node.group) is not None]
    for a, b in pairs:
        low, high = sorted((root(a), root(b)))
        part[high] = low
    found: dict[int, list[int]] = {}
    for n in range(len(nodes)):
        found.setdefault(root(n), []).append(n)
    return list(found.values())


def _within(edges: Sequence[Edge], those: Sequence[int]) -> tuple[list[int], list[Edge]]:
    """The lines of one part: which they are, and they themselves with their boxes counted within the part."""
    at = {n: i for i, n in enumerate(those)}
    lines = [n for n, e in enumerate(edges) if e.tail in at]
    return lines, [replace(edges[n], tail=at[edges[n].tail], head=at[edges[n].head]) for n in lines]


def _together(parts: list[tuple[Placed, list[int], list[int], list[int]]], boxes: int, lines: int, groups: int,
              room: Room) -> Placed:
    nothing = Rect(0, 0, 0, 0)
    made = Placed([nothing] * boxes, [[]] * lines, [None] * lines, [nothing] * groups, [nothing] * groups)
    widest = max(room.width, *(part.width for part, *_ in parts))
    x = y = high = 0.0
    for part, own_boxes, own_lines, own_groups in parts:
        if x and x + part.width > widest:
            x, y, high = 0.0, y + high + GROUPS_APART, 0.0
        moved = part.moved(x, y)
        for whole, own, places in ((made.nodes, moved.nodes, own_boxes), (made.paths, moved.paths, own_lines),
                                   (made.labels, moved.labels, own_lines), (made.groups, moved.groups, own_groups),
                                   (made.titles, moved.titles, own_groups)):
            for n, one in zip(places, own, strict=True):
                whole[n] = one  # type: ignore[assignment]
        made.width, made.height = max(made.width, x + part.width), max(made.height, y + part.height)
        x, high = x + part.width + GROUPS_APART * 1.5, max(high, part.height)
        made.crossings += part.crossings
    return made


def _amounts(diagram: Diagram, nodes: list[Node], made: Fitted, room: Room) -> Placed:
    """From left to right, each box as high as what goes through it, each link's figure where it leaves."""
    into = [sum(k.value or 0 for k in diagram.links if k.end == n) for n in range(len(nodes))]
    out = [sum(k.value or 0 for k in diagram.links if k.start == n) for n in range(len(nodes))]
    whole = max(sum(v for v, i in zip(out, into, strict=True) if not i), *into, *out)
    made.thick = [max((link.value or 0) / whole * BANDS_HIGH, 0.8) for link in diagram.links]
    single = {n for n in range(len(nodes)) if sum(k.start == n for k in diagram.links) == 1}
    said = {n for n in single if (into[n] or out[n]) == out[n]}  # the box itself has the same figure
    made.labels = [None if link.start in said else words for link, words in zip(diagram.links, made.labels,
                                                                                strict=True)]
    edges = [replace(e, label=None) for e in _edges(diagram, made)]
    for n, node in enumerate(nodes):
        for side in ("tail", "head"):
            slots = sum(max(e.thick, BAND_SLOT) for e in edges if getattr(e, side) == n)
            node.along = max(node.along, slots)
    straight = max((w.width for w in made.labels if w), default=0.0) + 10
    style = Style(bands=straight + BAND_WAY, straight=straight, slot=BAND_SLOT)
    parts = []
    for those in _parts(nodes, edges):
        lines, joined = _within(edges, those)
        parts.append((layered(_turned(nodes[n] for n in those), joined, sideways=True, style=style).turned(), those,
                      lines, list[int]()))
    placed = _together(parts, len(nodes), len(edges), 0, Room(0, 0))
    placed.labels = [Rect(path[0][0] + CLOSE / 2, path[0][1] - words.height / 2, words.width, words.height)
                     if words else None for path, words in zip(placed.paths, made.labels, strict=True)]
    return placed
