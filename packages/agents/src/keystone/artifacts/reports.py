"""The report kind: a document to read, as PDF and Word."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from pydantic import Field

from keystone.artifacts import pdf, word
from keystone.artifacts.charts import ChartSpec, plan
from keystone.artifacts.content import Content, DocumentSpec, TableSpec, figures, filled, table
from keystone.artifacts.diagrams.spec import DiagramSpec
from keystone.artifacts.diagrams.spec import plan as plan_diagram
from keystone.artifacts.kinds import ARTIFACT_KINDS, ArtifactKind, ArtifactSpec, File, Made, file_name
from keystone.artifacts.material import Material
from keystone.verify.schemas import Figure

ROWS, COLUMNS = 40, 8
"""What a table on a page has room for."""


class SectionSpec(ArtifactSpec):
    """One section. On the page: its paragraphs, key figures, charts, diagrams, tables, then its bullets."""

    heading: str
    paragraphs: list[str] = Field(default_factory=list, description="plain text, figures as references")
    figures: list[Figure] = Field(default_factory=list, max_length=8, description="figures to show large")
    charts: list[ChartSpec] = Field(default_factory=list, max_length=4)
    diagrams: list[DiagramSpec] = Field(default_factory=list, max_length=2, description=(
        "where a picture of steps, of who is under whom or of who sends what to whom says it better than text"))
    tables: list[TableSpec] = Field(default_factory=list, max_length=4, description=(
        f"each up to {ROWS} rows and {COLUMNS} columns"))
    bullets: list[str] = Field(default_factory=list, description="short points, figures as references")


class ReportSpec(DocumentSpec):
    summary: str = Field(description="what the reader must take away, in a few sentences, figures as references")
    sections: list[SectionSpec] = Field(min_length=1, max_length=20)

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        for n, section in enumerate(self.sections):
            at = f"sections[{n}]"
            if not any((section.paragraphs, section.figures, section.charts, section.diagrams, section.tables,
                        section.bullets)):
                yield at, "the section is empty: fill it or leave it out"
            for i, chart in enumerate(section.charts):
                yield from ((f"{at}.charts[{i}]", why) for _, why in chart.problems(material))
            for i, diagram in enumerate(section.diagrams):
                yield from ((f"{at}.diagrams[{i}].{place}".rstrip("."), why)
                            for place, why in diagram.problems(material))
            for i, one in enumerate(section.tables):
                yield from ((f"{at}.tables[{i}]", why) for why in one.faults(material, ROWS, COLUMNS))


@ARTIFACT_KINDS.register("report")
class ReportKind(ArtifactKind):
    name = "report"
    about = ("a document to read or print (.pdf and .docx): a summary, sections of text, figures, and charts, "
             "diagrams and tables of its own: none has to be made for it first")
    guide = ("Write for somebody who was not in the chat. The summary gives the answer first; each section after it "
             "carries one part of it. Say what a figure means, not only what it is. A chart or a table stands where it "
             "tells more than a sentence would, and the text beside it does not repeat its rows. Leave out what the "
             "request did not ask for. Paragraphs are plain text: no markdown. Type sizes, margins and places "
             "are set by code: write nothing about them, in the caveats neither. One page holds the summary, one chart "
             "or diagram, and about 150 words more; the steps a diagram shows are not told again beside it.")
    spec = ReportSpec

    def make(self, spec: ReportSpec, material: Material) -> Made:
        parts = [Content("", [material.text(spec.summary)])]
        parts += [Content(material.text(s.heading), [material.text(p) for p in s.paragraphs],
                          figures(material, s.figures),
                          [*(plan(c, material) for c in s.charts), *(plan_diagram(d, material) for d in s.diagrams)],
                          [table(material, t) for t in s.tables], [material.text(b) for b in s.bullets])
                  for s in spec.sections]
        document = filled(spec, parts, material)
        data, pages = pdf.write(document, material)
        files = [File(file_name(document.title, "pdf"), data),
                 File(file_name(document.title, "docx"), word.write(document, material))]
        record: dict[str, Any] = {"pages": pages, "sections": len(spec.sections), **document.record()}
        return Made(document.title, files, record, notes=document.notes)
