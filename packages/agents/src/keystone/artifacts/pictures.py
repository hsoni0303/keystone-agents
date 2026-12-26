"""The chart and the diagram kind: one of them as a picture, with the data a client needs to draw it itself."""

from __future__ import annotations

from keystone.artifacts.charts import ChartSpec, plan
from keystone.artifacts.diagrams import mermaid
from keystone.artifacts.diagrams.spec import DiagramSpec
from keystone.artifacts.diagrams.spec import plan as plan_diagram
from keystone.artifacts.drawing import Drawn, draw, framed, in_words, png, svg, texts
from keystone.artifacts.fonts import font_for
from keystone.artifacts.kinds import ARTIFACT_KINDS, ArtifactKind, File, Made, NotedSpec, file_name
from keystone.artifacts.material import Material
from keystone.core.words import phrase
from keystone.verify.schemas import references_in

SOURCE = phrase("Source: {}")


class ChartArtifact(ChartSpec, NotedSpec):
    """A chart on its own."""


@ARTIFACT_KINDS.register("chart")
class ChartKind(ArtifactKind):
    name = "chart"
    about = "one chart of a held list (.svg and .png): a course over time, a ranking, the parts of a whole"
    in_chat = True
    guide = ("Choose the form by what the reader is to see: bars for a ranking, line for a course over time, share for "
             "parts of one whole. One chart shows one thing. The title says what is drawn, not how. Draw what the "
             "request is about, not every column there is.")
    spec = ChartArtifact

    def make(self, spec: ChartArtifact, material: Material) -> Made:
        return _pictured(plan(spec, material), spec, material)


class DiagramArtifact(DiagramSpec, NotedSpec):
    """A diagram on its own."""


@ARTIFACT_KINDS.register("diagram")
class DiagramKind(ArtifactKind):
    name = "diagram"
    about = ("one diagram of boxes and lines (.svg and .png), with its source to edit (.mmd): how something goes step "
             "by step, who or what is under whom, who sends what to whom, or how much goes from where to where")
    in_chat = True
    from_data = False
    guide = ("Say what boxes there are and what joins them; code decides where they stand. A box holds a few words: a "
             "step begins with a verb, a decision is a question, and each way out of it has its answer in `text`. "
             "Draw what the request asks for and the sources hold, nothing you add yourself. When a held list has a "
             "row for each link, or for each one and who is above, name it in `rows` instead of writing the boxes. A "
             "figure goes into `detail` as a reference. Number nothing: the lines show the order. With more than about "
             "twenty boxes, draw the whole with its parts as boxes, not every detail.")
    spec = DiagramArtifact

    def make(self, spec: DiagramArtifact, material: Material) -> Made:
        diagram = plan_diagram(spec, material)
        made = _pictured(diagram, spec, material)
        made.files.append(File(file_name(diagram.title, "mmd"), mermaid.source(diagram).encode()))
        return made


def _pictured(shown: Drawn, spec: NotedSpec, material: Material) -> Made:
    """The picture's files, with what is to be known about its data below it."""
    shown.remarks += [material.text(c) for c in spec.caveats]
    shown.remarks += [material.say(SOURCE, line) for line in material.source_lines(references_in(spec))]
    font, note = font_for(texts(shown, material.theme, material.number), material.theme)
    drawing = framed(draw(shown, material.theme, font, material.number))
    words = in_words(shown, material)
    files = [File(file_name(shown.title, "svg"), svg(drawing, font, shown.title, words)),
             File(file_name(shown.title, "png"), png(drawing))]
    return Made(shown.title, files, shown.record(), {**shown.data(), "words": words}, [note] if note else [])
