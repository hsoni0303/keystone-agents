"""Diagrams. A model says what boxes there are and what joins them, or names the held list that says so; code reads the
figures, says what can't be drawn, and works out where everything goes. `plan` gives a `Diagram`, which
`keystone.artifacts.diagrams.sketch` draws and clients can draw themselves."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

from pydantic import Field

from keystone.artifacts.diagrams.diagram import Box, Diagram, Form, Link, Shape
from keystone.artifacts.diagrams.fit import PAGE, Room, fitted
from keystone.artifacts.kinds import ArtifactError, ArtifactSpec
from keystone.artifacts.material import DRAWN_FROM, Material
from keystone.core.errors import KeystoneError
from keystone.core.units import addable, is_number
from keystone.core.words import phrase
from keystone.verify.schemas import Name, Ref, column_keys

MOST_BOXES, MOST_LINKS, MOST_LANES = 40, 60, 8
LONGEST_TEXT, LONGEST_LABEL = 90, 60
ABOVE_UNKNOWN = phrase("{} are under somebody or something that is not in the list.")


class BoxSpec(ArtifactSpec):
    id: Name = Field(description="a short name of its own that the links use; no reader sees it")
    text: str = Field(description=f"what stands in it: a few words, up to {LONGEST_TEXT} characters")
    detail: str | None = Field(None, description=(
        "a smaller line below, such as who does it or a figure as a reference; amounts: left out, code writes the "
        "total there"))
    shape: Shape = Field("step", description=(
        "flow only. step: something is done. decision: a question whose answer says where it goes on. end: where it "
        "starts or ends. store: where something is kept"))
    group: str | None = Field(None, description=(
        "flow only: the part it belongs to, such as a department; boxes with the same words here stand in one frame"))


class LinkSpec(ArtifactSpec):
    start: Name = Field(description="the id of the box it comes from")
    end: Name = Field(description="the id of the box it leads to")
    text: str | None = Field(None, description=(
        f"flow and sequence: what stands on it, up to {LONGEST_LABEL} characters, such as the answer of a decision or "
        "what is sent"))
    value: Ref | None = Field(None, description="amounts only: the figure it is as wide as, e.g. {q1.rows[0].count}")
    dashed: bool = Field(False, description="for what is not the usual way, or for a reply")


class LinkedRows(ArtifactSpec):
    """A held list each row of which is one link. Code reads the names and figures and makes the boxes."""

    source: Ref = Field(description="the held list, e.g. {q1.rows}")
    start: Name = Field(description="the column of where a link comes from; tree: of who or what is above")
    end: Name = Field(description="the column of where it leads; tree: the name of each one")
    key: Name | None = Field(None, description=(
        "tree: the column that `start` refers to, when that is not the name but a number or a code"))
    value: Name | None = Field(None, description="the column of what stands on the link; amounts: its width")
    details: list[Name] = Field(default_factory=list, max_length=2, description=(
        "columns shown smaller below the name in `end`, such as a role"))


class DiagramSpec(ArtifactSpec):
    """One diagram: boxes and links, or a held list that has them."""

    form: Form = Field(description=(
        "flow: steps, decisions and what follows what. tree: who or what is under whom, such as an organisation. "
        "sequence: who sends what to whom, in time; the links in their order. amounts: how much goes from where to "
        "where, each link as wide as its figure"))
    title: str = Field(description="what the diagram shows, in a few words, figures as references")
    boxes: list[BoxSpec] = Field(default_factory=list, description="in the order they are read; sequence: who takes "
                                                                   "part, from left to right")
    links: list[LinkSpec] = Field(default_factory=list, description="tree: from the upper to the lower")
    rows: LinkedRows | None = Field(None, description="in place of `boxes` and `links`, when a held list says it all")
    note: str | None = Field(None, description="one line below the title, figures as references")

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        yield from self.faults(material, PAGE)

    def faults(self, material: Material, room: Room) -> Iterator[tuple[str, str]]:
        """What keeps it from being drawn where it has this room."""
        found = list(self._form_problems(material))
        yield from found
        if found:
            return
        try:
            fitted(plan(self, material), material.theme, room)
        except KeystoneError as exc:
            yield "", exc.advice

    def _form_problems(self, material: Material) -> Iterator[tuple[str, str]]:
        if self.rows is not None:
            if self.boxes or self.links:
                yield "rows", "the list has the boxes and links: leave `boxes` and `links` out, or `rows`"
            return
        if not self.boxes:
            yield "boxes", "there is nothing to draw: say what boxes there are, or name a held list in `rows`"
        ids = Counter(box.id for box in self.boxes)
        for one, times in ids.items():
            if times > 1:
                yield "boxes", f"{times} boxes have the id '{one}': give each its own"
        for n, box in enumerate(self.boxes):
            yield from ((f"boxes[{n}]{field}", why) for field, why in self._box_problems(box, material))
        for n, link in enumerate(self.links):
            for one in {link.start, link.end} - ids.keys():
                yield f"links[{n}]", f"there is no box '{one}'; known: {', '.join(ids)}"
            if link.text and len(material.text(link.text)) > LONGEST_LABEL:
                yield f"links[{n}].text", f"longer than {LONGEST_LABEL} characters: say it in a few words"
            yield from ((f"links[{n}]", why) for why in self._link_problems(link))

    def _box_problems(self, box: BoxSpec, material: Material) -> Iterator[tuple[str, str]]:
        for name, text in (("text", box.text), ("detail", box.detail or "")):
            if len(material.text(text)) > LONGEST_TEXT:
                yield f".{name}", f"longer than {LONGEST_TEXT} characters: say it in a few words"
        if not box.text.strip():
            yield ".text", "the box is empty"
        if self.form == "amounts" and box.detail:
            yield ".detail", "code writes there how much goes through the box: leave it out"
        if self.form != "flow" and (box.shape != "step" or box.group):
            yield "", f"`shape` and `group` are for a flow, not for {self.form}: leave them out"
        if self.form == "flow" and box.shape == "decision" and sum(k.start == box.id for k in self.links) < 2:
            yield "", "a decision has two ways out or more: add the missing link, or make it a step"

    def _link_problems(self, link: LinkSpec) -> Iterator[str]:
        if link.start == link.end and self.form != "sequence":
            yield "it joins a box to itself: leave it out, or add the step that leads back"
        if self.form == "amounts" and not link.value:
            yield "it has no `value`: name the figure it is as wide as"
        if self.form == "sequence" and not link.text:
            yield "say in `text` what is sent"
        if self.form in ("tree", "amounts") and link.text:
            yield f"nothing is written on the links of {self.form}: put the words into a box"
        if self.form == "flow" and not link.text and any(b.id == link.start and b.shape == "decision"
                                                         for b in self.boxes):
            yield "it leaves a decision: say in `text` which answer leads there"


def plan(spec: DiagramSpec, material: Material) -> Diagram:
    """The diagram a spec asks for, its figures filled in. Raises what is wrong with it."""
    made = Diagram(spec.form, material.text(spec.title), material.text(spec.note) if spec.note else None, [], [])
    if spec.rows is not None:
        _from_rows(made, spec.rows, material)
    else:
        _from_words(made, spec, material)
    _can_be_drawn(made)
    if made.form == "amounts":
        _totals(made, material)
    return made


def _from_words(made: Diagram, spec: DiagramSpec, material: Material) -> None:
    at = {box.id: n for n, box in enumerate(spec.boxes)}
    for box in spec.boxes:
        group = material.text(box.group).strip() if box.group else ""
        if group and group not in made.groups:
            made.groups.append(group)
        made.boxes.append(Box(material.text(box.text), material.text(box.detail) if box.detail else None, box.shape,
                              made.groups.index(group) if group else None))
    units: list[str | None] = []
    for link in spec.links:
        if link.start not in at or link.end not in at:
            raise ArtifactError(f"there is no box '{link.start if link.start not in at else link.end}'")
        one = Link(at[link.start], at[link.end], material.text(link.text) if link.text else None, link.dashed)
        if link.value:
            found = material.found(link.value)
            one.value = _amount(found.value, link.value)
            units.append(found.unit)
        made.links.append(one)
    _one_unit(made, units)


class _Linked:
    """A held list read by the columns that make links of its rows."""

    def __init__(self, rows: LinkedRows, material: Material) -> None:
        names = [n for n in (rows.start, rows.end, rows.key, rows.value, *rows.details) if n]
        self.grid = material.grid(rows.source, names)
        self.keys, _ = column_keys(names, self.grid.rows)
        self.places = {column.key: n for n, column in enumerate(self.grid.columns)}
        self.lines = [n for n, row in enumerate(self.grid.rows) if row[self.keys[rows.end]] is not None]

    def value(self, line: int, name: str) -> Any:
        return self.grid.rows[line][self.keys[name]]

    def shown(self, line: int, name: str) -> str | None:
        """A cell as readers see it; None where there is nothing in it."""
        there = self.value(line, name) is not None
        return self.grid.shown[line][self.places[self.keys[name]]] if there else None

    def unit(self, name: str) -> str | None:
        return self.grid.columns[self.places[self.keys[name]]].unit


def _from_rows(made: Diagram, rows: LinkedRows, material: Material) -> None:
    if made.form in ("amounts", "sequence") and not rows.value:
        raise ArtifactError("nothing says how wide the links are, or what is sent", fix="name the column in `value`")
    held = _Linked(rows, material)
    at, ends = _boxes_of(made, rows, held)
    alone = 0 if rows.key or made.form != "tree" else _under_nobody(rows, held)
    for line, end in zip(held.lines, ends, strict=True):
        above = held.value(line, rows.start)
        if above not in at:
            alone += above is not None
            continue
        link = Link(at[above], end)
        if made.form == "amounts" and rows.value:
            link.value = _amount(held.value(line, rows.value), rows.value)
        elif rows.value:
            link.text = held.shown(line, rows.value)
        made.links.append(link)
    if made.form == "amounts" and rows.value:
        _one_unit(made, [held.unit(rows.value)])
    if alone:
        made.remarks.append(material.say(ABOVE_UNKNOWN, alone))
    if not held.grid.complete:
        made.remarks.append(material.say(DRAWN_FROM, some=len(held.grid.rows), all=held.grid.total))


def _under_nobody(rows: LinkedRows, held: _Linked) -> int:
    """How many are under a name that has no row of its own. A list without anybody at the top names those above only
    beside the others, and lacks nothing."""
    listed = {held.value(line, rows.end) for line in held.lines}
    above = [held.value(line, rows.start) for line in held.lines]
    return sum(a is not None and a not in listed for a in above) if None in above else 0


def _boxes_of(made: Diagram, rows: LinkedRows, held: _Linked) -> tuple[dict[Any, int], list[int]]:
    """A box for each name, in the order they come: where each is, by what links refer to, and where each row leads."""
    at: dict[Any, int] = {}

    def box(value: Any, text: str | None) -> int:
        if value not in at:
            at[value] = len(made.boxes)
            made.boxes.append(Box(text or ""))
        return at[value]

    ends = []
    for line in held.lines:
        if not rows.key and (text := held.shown(line, rows.start)):
            box(held.value(line, rows.start), text)
        ends.append(box(held.value(line, rows.key or rows.end), held.shown(line, rows.end)))
        details = ", ".join(text for name in rows.details if (text := held.shown(line, name)))
        made.boxes[ends[-1]].detail = details or made.boxes[ends[-1]].detail
    return at, ends


def _amount(value: Any, where: str) -> float:
    if not is_number(value):
        raise ArtifactError(f"{where} is no figure a link could be as wide as")
    if value < 0:
        raise ArtifactError(f"{where} is below zero, and no link can be as wide as that", fix="draw a chart")
    return float(value)


def _one_unit(made: Diagram, units: list[str | None]) -> None:
    if len(set(units)) > 1 or (made.form == "amounts" and units and not addable(units[0], units[0])):
        raise ArtifactError("these figures do not add up, so no link can stand for a part of a box",
                            fix="name figures of one kind that can be added, or draw a flow with them as details")
    made.unit = units[0] if units else None


def _can_be_drawn(made: Diagram) -> None:
    """Whether the form suits what there is to draw."""
    if len(made.boxes) < 2:
        raise ArtifactError("a diagram needs two boxes or more", fix="say it in words")
    for count, most, what in ((len(made.boxes), MOST_BOXES, "boxes"), (len(made.links), MOST_LINKS, "links")):
        if count > most:
            raise ArtifactError(f"{count} {what} are more than can be read ({most})", fix=(
                "draw one part of it, or leave out what the reader does not need to know"))
    if not made.links:
        raise ArtifactError("nothing is joined", fix="add the links, or make it a list in words")
    if made.form == "sequence" and len(made.boxes) > MOST_LANES:
        raise ArtifactError(f"{len(made.boxes)} who take part are more than fit beside each other ({MOST_LANES})",
                            fix="put those together who do the same")
    if made.form == "tree":
        above = Counter(link.end for link in made.links)
        several = next((n for n, times in above.items() if times > 1), None)
        if several is not None:
            raise ArtifactError(f"'{made.boxes[several].text}' is under more than one, so it is no tree",
                                fix="keep one of the links, or draw a flow")
    if made.form in ("tree", "amounts") and (around := made.circle()):
        raise ArtifactError(f"the links go round in a circle: {' → '.join(around)}", fix=(
            "leave out the one that leads back, or draw a flow"))
    pairs = Counter((link.start, link.end) for link in made.links)
    (start, end), times = pairs.most_common(1)[0]
    if times > 1 and made.form == "amounts":
        raise ArtifactError(f"{times} links lead from '{made.boxes[start].text}' to '{made.boxes[end].text}'",
                            fix="get them added up first")


def _totals(made: Diagram, material: Material) -> None:
    """What comes into a box, or leaves it where nothing comes in, stands in it; what has no width is left out."""
    made.links = [link for link in made.links if link.value]
    if not made.links:
        raise ArtifactError("every figure is zero, so there is nothing to draw", fix="say it in words")
    for n, box in enumerate(made.boxes):
        into = sum(link.value or 0 for link in made.links if link.end == n)
        out = sum(link.value or 0 for link in made.links if link.start == n)
        shown = material.number(into or out, made.unit)
        box.detail = f"{shown}, {box.detail}" if box.detail else shown
    for link in made.links:
        link.text = material.number(link.value, made.unit)
