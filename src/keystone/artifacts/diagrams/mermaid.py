"""A diagram as Mermaid source: text that people change by hand, and that many editors and wikis draw."""

from __future__ import annotations

import mimetypes
import re

from keystone.artifacts.diagrams.diagram import Box, Diagram

mimetypes.add_type("text/vnd.mermaid", ".mmd")

SHAPES = {"step": ("[", "]"), "decision": ("{", "}"), "end": ("([", "])"), "store": ("[(", ")]")}
_NOT_PLAIN = re.compile(r'[#";<>&`\\%{}\[\]|]')


def source(diagram: Diagram) -> str:
    if diagram.form == "sequence":
        return _sequence(diagram)
    if diagram.form == "amounts":
        return _amounts(diagram)
    return _flow(diagram)


def _plain(text: str) -> str:
    """The text with what Mermaid would read as its own signs written as their numbers."""
    return _NOT_PLAIN.sub(lambda found: f"#{ord(found[0])};", " ".join(text.split()))


def _head(diagram: Diagram, kind: str) -> list[str]:
    title = diagram.title.replace("\\", "\\\\").replace('"', '\\"')
    return ["---", f'title: "{" ".join(title.split())}"', "---", kind]


def _words(box: Box) -> str:
    return _plain(box.text) + (f"<br/>{_plain(box.detail)}" if box.detail else "")


def _flow(diagram: Diagram) -> str:
    lines = _head(diagram, "flowchart TD")
    for group in (None, *range(len(diagram.groups))):
        own = [(n, box) for n, box in enumerate(diagram.boxes) if box.group == group]
        lines += [f'  subgraph g{group}["{_plain(diagram.groups[group])}"]'] if group is not None else []
        for n, box in own:
            opening, closing = SHAPES[box.shape]
            lines.append(f'  {"  " if group is not None else ""}n{n}{opening}"{_words(box)}"{closing}')
        lines += ["  end"] if group is not None else []
    for link in diagram.links:
        arrow = {(True, True): "-.-", (True, False): "-.->", (False, True): "---", (False, False): "-->"}[
            link.dashed, diagram.form == "tree"]
        lines.append(f"  n{link.start} {arrow}" + (f'|"{_plain(link.text)}"|' if link.text else "") + f" n{link.end}")
    return "\n".join([*lines, ""])


def _sequence(diagram: Diagram) -> str:
    lines = _head(diagram, "sequenceDiagram")
    lines += [f"  participant n{n} as {_words(box)}" for n, box in enumerate(diagram.boxes)]
    lines += [f"  n{link.start}{'-->>' if link.dashed else '->>'}n{link.end}: {_plain(link.text or '')}"
              for link in diagram.links]
    return "\n".join([*lines, ""])


def _amounts(diagram: Diagram) -> str:
    """Its rows as Mermaid reads them, a table of three columns; it takes the names as they are."""
    def cell(text: str) -> str:
        return '"' + " ".join(text.split()).replace('"', '""') + '"'

    rows = [f"{cell(diagram.boxes[k.start].text)},{cell(diagram.boxes[k.end].text)},{k.value or 0:.15g}"
            for k in diagram.links]
    return "\n".join([*_head(diagram, "sankey-beta"), *rows, ""])
