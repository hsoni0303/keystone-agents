# Diagrams

How something goes step by step, who reports to whom, who sends what to whom, how much goes from where to where: an agent draws it as a picture that reads well on a screen, in a report and on a slide. The agent says what boxes there are and what joins them. Code decides where everything stands, fills in the figures, and draws. No browser, no office program and no other package is needed beyond the `artifacts` extra.

## Ask for one

A diagram is one of the [files agents make](artifacts.md), so an agent with the tool `make_artifact` can draw already:

```yaml
agents:
  librarian:
    kind: worker
    description: Knows the rules, the staff and the figures of a city library.
    tools: [lending_rules, staff, make_artifact]
```

```python
from keystone.agents import Keystone

ks = Keystone.from_yaml("examples/library")
reply = ks.ask_sync("Draw how a loan goes from request to return.", thread_id="t1")
for made in reply.artifacts:
    for file in made["files"]:
        print(ks.file("t1", made["id"], file["name"]))
```

You get three files:

| File | For |
|---|---|
| `.svg` | Web pages and print: sharp at any size, its text can be selected |
| `.png` | Chats, mails and documents |
| `.mmd` | Changing it by hand: the same diagram as [Mermaid](https://mermaid.js.org) source, which many editors and wikis draw |

"Leave out the reminder" or "put the desk's steps in one frame" makes a new version.

To take diagrams away from agents: `artifacts: {kinds: {diagram: {enabled: false}}}`.

## Four forms

The agent chooses the form by what you ask.

| Form | Shows | Ask, for example |
|---|---|---|
| `flow` | Steps, decisions, where something is kept, what leads back; parts of it in frames | "Draw how a loan goes from request to return." |
| `tree` | Who or what is under whom | "Show who reports to whom." |
| `sequence` | Who sends what to whom, in time | "Draw who sends what to whom when we borrow a book from another library." |
| `amounts` | How much goes from where to where, each line as wide as its figure (a Sankey diagram) | "Draw our loans from the branches to the kinds of item, each line as wide as its loans." |

A flow can carry figures too: "Draw the steps of signing up, with how many people got through each."

## Where boxes and figures come from

What stands in a diagram comes from what the agent's tools returned, like everything else in an answer.

- **From a list.** When a tool returns a row for each link, or a row for each person with who is above, the agent only names the columns. Code reads the names and draws the boxes, so nobody is forgotten or misspelt. This tool is all that "who reports to whom" needs:

  ```python
  from keystone.tools import ToolMeta, tool

  @tool(meta=ToolMeta(kind="rows", whole=True))
  def staff() -> dict:
      """Everybody who works at the library: name, role, and the name of who they report to."""
      return {"rows": [{"name": "Amara Okafor", "role": "Director", "reports_to": None},
                       {"name": "Lena Brandt", "role": "Head of lending", "reports_to": "Amara Okafor"}]}
  ```

- **From a text**, such as your rules: the agent puts each step in its own words.
- **Figures** are always references, never typed: `{p1.rows[0].people} people`. A typed one goes back.
- In `amounts`, code writes the total into each box and the figure on each line. Figures that do not add up, such as percentages, are refused.

If a list was cut short, or somebody's superior is not in it, the picture says so below.

## What is checked

Before anything is drawn, code looks for:

- links to boxes that do not exist, a decision with one way out, a way out of a decision without its answer, a tree in which something is under two others, amounts that go round in a circle;
- anything that lies over something else: a box, a line, a label, a frame or its title;
- text too small to read. A diagram is laid out in several ways (downwards, sideways, with narrower boxes) and the largest is kept. If even that would be drawn below 70 % of its size on a page, it goes back to the agent with what to do: fewer boxes, fewer words, or two diagrams.

At most 40 boxes and 60 links fit into one diagram, and 8 who take part in a sequence. About 20 boxes is what people still read with ease.

What code cannot check is whether a step taken from a *text* is right: a diagram of your rules is as good as the agent's reading of them. Boxes from a list are exact.

## In reports and on slides

Ask for it: "Write a one-page PDF for new colleagues that explains how a loan goes, with a diagram of the steps." A section of a report takes up to two diagrams, a slide takes one in place of a chart or a table. They are part of that document's draft and pass the same checks, for the room they have there: a slide is lower than a page, so less fits. When the last page of a PDF would be less than a quarter full, its diagrams are drawn a little smaller, as long as they can still be read.

On slides and in Word a diagram is a picture, not shapes to move about. To change it, ask the agent or edit the `.mmd` file.

## Colours, fonts, languages

Diagrams follow the `theme` of your files, as charts do:

```yaml
artifacts:
  theme: {accent: "#0b6e4f", font: ./brand/Text.ttf, bold_font: ./brand/Text-Bold.ttf}
```

Text in scripts whose letters join or change places (Arabic, Hebrew, Hindi, Bengali, Tamil, Thai and others) is set the way it is written, and a diagram in Arabic runs from right to left. That needs a font with these letters on the machine, for example Noto, or one named in the theme. When something is missing, the file's notes say so.

## Drawing without a model

In a tool or a script of your own you can hand over the boxes yourself:

```python
from keystone.artifacts import Theme
from keystone.artifacts.diagrams.diagram import Box, Diagram, Link
from keystone.artifacts.diagrams.sketch import draw
from keystone.artifacts.drawing import framed, png
from keystone.artifacts.fonts import font_for

diagram = Diagram(form="flow", title="A lost card", note=None,
                  boxes=[Box("Card lost", shape="end"), Box("Block the card"), Box("Print a new one")],
                  links=[Link(0, 1), Link(1, 2, "for a fee")])
theme = Theme()
font, _ = font_for(diagram.texts(), theme)
picture = png(framed(draw(diagram, theme, font)))
```

`deliver` keeps it with the thread, as [files your own tools make](artifacts.md#files-your-own-tools-make) shows.

## With Mermaid or Graphviz instead

If you would rather have Mermaid's look, keep the draft and its checks and change only who draws. This needs Mermaid's own command, `mmdc`, which brings Node and a browser:

```python
import subprocess
from keystone.artifacts import File, Made, file_name
from keystone.artifacts.diagrams import mermaid
from keystone.artifacts.diagrams.spec import plan
from keystone.artifacts.pictures import DiagramKind

class MermaidDiagram(DiagramKind):
    def make(self, spec, material):
        diagram = plan(spec, material)                    # figures filled in, links checked
        source = mermaid.source(diagram).encode()
        picture = subprocess.run(["mmdc", "-i", "-", "-o", "-", "-e", "svg"], input=source, capture_output=True,
                                 check=True, timeout=60).stdout
        files = [File(file_name(diagram.title, end), data) for end, data in (("svg", picture), ("mmd", source))]
        return Made(diagram.title, files, diagram.record(), diagram.data())
```

```yaml
artifacts:
  kinds:
    diagram: {import: "my_library.diagrams:MermaidDiagram"}     # takes the place of ours
```

For Graphviz, write `digraph` lines from `diagram.boxes` and `diagram.links` and call `dot -Tsvg` the same way. Below such a picture you say yourself what the source was; ours does that for you.

## A kind of your own

For a form that is missing, such as a timeline or a floor plan, write a kind with a spec of its own: [A kind of your own](artifacts.md#a-kind-of-your-own). `diagram` can stay switched on beside it; agents choose by each kind's `about`.

## What it does not do yet

- Frames inside frames, lanes for each department, loops and alternatives in a sequence, timelines, state and Gantt charts, mind maps.
- Shapes that can be moved in PowerPoint.
- Long chains folded into two columns: past about 14 steps in one line, the text gets small.
- Chinese and Japanese text is broken only at spaces.
- In PDF and PNG files, text in joined scripts is drawn as a picture and cannot be searched; in the SVG it can.
