"""A diagram with its texts and figures filled in: what is laid out and drawn, and what clients can draw themselves."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Form = Literal["flow", "tree", "sequence", "amounts"]
Shape = Literal["step", "decision", "end", "store"]


@dataclass
class Box:
    text: str
    detail: str | None = None
    shape: Shape = "step"
    group: int | None = None


@dataclass
class Link:
    start: int
    end: int
    """The places of its boxes in the diagram's list."""
    text: str | None = None
    dashed: bool = False
    value: float | None = None


@dataclass
class Diagram:
    form: Form
    title: str
    note: str | None
    boxes: list[Box]
    links: list[Link]
    groups: list[str] = field(default_factory=list)
    unit: str | None = None
    remarks: list[str] = field(default_factory=list)
    """What code left out, shown below the diagram."""

    def data(self) -> dict[str, Any]:
        return asdict(self)

    def record(self) -> dict[str, Any]:
        return {"form": self.form, "boxes": len(self.boxes), "links": len(self.links)}

    def texts(self) -> Iterator[str]:
        """Every text on it."""
        for box in self.boxes:
            yield from (box.text, box.detail or "")
        yield from (link.text or "" for link in self.links)
        yield from (*self.groups, *self.remarks, self.title, self.note or "")

    def circle(self) -> list[str]:
        """The words of the boxes on a way that leads back to where it began; empty when there is none."""
        after: dict[int, list[int]] = {}
        for link in self.links:
            after.setdefault(link.start, []).append(link.end)
        done: set[int] = set()
        for start in range(len(self.boxes)):
            way, turns = [start], [iter(after.get(start, []))]
            while way and way[-1] not in done:
                following = next(turns[-1], None)
                if following is None:
                    done.add(way.pop())
                    turns.pop()
                elif following in way:
                    return [self.boxes[n].text for n in [*way[way.index(following):], following]]
                elif following not in done:
                    way.append(following)
                    turns.append(iter(after.get(following, [])))
        return []
