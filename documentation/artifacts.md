# Files agents make

Charts, diagrams, reports, workbooks, slides and exports, made from what the agents found. Needs the extra: `pip install "keystone-agents[artifacts]"`. Nothing else is installed: no browser, no office program, no container. Only [small web apps](apps.md), which are off by default, are tried in a browser if you want that.

## Switch it on

Give an agent the tool `make_artifact`:

```yaml
agents:
  librarian:
    kind: worker
    description: Keeps the figures and the programme of a city library.
    tools: [branch_figures, monthly_loans, query, calculate, make_artifact]
```

Then ask: "Write a one-page report for the board on how the branches did this year." The whole example is in `examples/library`.

It can be any agent of the team. What a member makes is handed over with the lead's answer.

## What it makes

| Kind | Files | For |
|---|---|---|
| `chart` | `.svg`, `.png` | One chart: bars, columns, line, stacked, share, scatter |
| `diagram` | `.svg`, `.png`, `.mmd` | How something goes, who is under whom, who sends what to whom, how much goes where: see [Diagrams](diagrams.md) |
| `report` | `.pdf`, `.docx` | Something to read or print: a summary, sections, figures, charts, diagrams, tables |
| `workbook` | `.xlsx` | Sheets laid out for reading, with totals as formulas and a sheet that says where the data came from |
| `slides` | `.pptx` | Something to present: points, large figures, charts, diagrams, small tables, speaker notes |
| `export` | `.xlsx`, `.csv` | The rows of held lists as they are, to use elsewhere |
| `design` | `.png`, `.pdf`, `.html` | Anything to be looked at: a poster, an invitation, a social post, a logo, slides drawn freely, a screen of an app. Off until you name it: see [Designs](#designs) |
| `app` | `.html` | A small web app to try things out in the data. Off until you name it: see [Small web apps](apps.md) |

In a bar or column chart where each label belongs to one group only, the colour shows the group and no empty places are left between the bars.

A report or a slide draws its own charts and diagrams; none has to be made for it first.

Several can be asked for at once; they are made at the same time. "Make the chart a line" makes a new version from the same data.

## How it works, and why you can trust the figures

1. The agent names a kind, what the file is for, and the held results it is made from.
2. A writer, an agent of its own, drafts what goes where. It cites figures and lists by reference and never types one. An export needs no writer.
3. Code checks the draft: every reference exists, no figure is typed, every comparison the writer states holds (one it forgot to state is asked for once), the chart suits the data, the text fits the slide and a chart's names can be read there, a chart's title names no row that it leaves out, a workbook's first sheet has six lines of its own at most, and there are as many slides as were asked for (in English; the first slide and the one on the data may be among them). Everything wrong goes back in one message; the writer corrects only those places.
4. Code fills in the values and makes the files. Workbooks and exports are read back and compared.
5. Code measures what was made (pages, sheets, rows, marks), and the answer quotes that.

A list its source cut short is not ranked or drawn as if it were whole.

## Designs

```yaml
artifacts:
  browser: docker                 # needed: it draws the sheets (`keystone computer build`)
  kinds:
    design: {enabled: true}
```

"Make a poster for the summer party." A writer drafts each sheet as HTML and CSS, up to twelve, in one of ten sizes: paper (`a4`, `a4_wide`, `a3`, `letter`), social posts (`square`, `story`), `wide`, `card`, `phone` and `website`. A browser in a container without a network draws them as pictures and one PDF. What it can't show properly goes back to the writer: words that run out of the sheet, are cut off by a box, are too small to be read, or hardly stand out from what is behind them.

A design needs no held data. A figure in it is cited or is the person's own, as everywhere. Its pictures are drawn shapes: it can't take photos or load any. It is a picture of a website or an app, and does nothing: to use one, ask for a [small web app](apps.md).

## Getting the files

```python
from keystone.agents import Keystone

ks = Keystone.from_yaml("examples/library")
reply = ks.ask_sync("Chart the loans of each branch.", thread_id="t1")
for made in reply.artifacts:
    for file in made["files"]:
        print(ks.file("t1", made["id"], file["name"]))
```

`keystone ask` prints the paths. The [server](server-and-ui.md) lists and serves them; for a chart it also gives the plotted data, so a client can draw its own.

## How they look

```yaml
artifacts:
  brand: {name: City Library, mark: ./brand/mark.png, footer: "Figures for internal use"}
  theme: {accent: "#0b6e4f", page: letter, font: ./brand/Text.ttf, bold_font: ./brand/Text-Bold.ttf}
  keep_days: 90
  model: careful        # one of your models:, for the writer; else the agent's own
```

Without `font`, keystone takes a font on the machine that has every character of the text. On a server without fonts, install some or name one. Every setting is in the [configuration reference](configuration-reference.md).

**Gains and losses, and columns that need a word.** The pack's `labels.yaml` marks them:

```yaml
columns:
  change: {label: Change, signed: true}      # bars in theme.gain and theme.loss, each with its sign
  turnover: {label: Turnover, explain: true} # a workbook's first sheet says what it means (from the tool's fields)
```

**Your own words and checks for whoever writes a file:** `artifacts.guide` is told to every writer besides the kind's own guide, and `artifacts.checks: {house_style: send_back}` adds [checks of your own](first-team.md#reports-answers-and-checks).

What keystone writes into a file by itself, such as "Page" and "Sources", follows `display.words`, and dates and numbers follow the project's formats. Months and days have their names in the project's language (`display.locale`; in Excel, in the reader's).

## A kind of your own

A kind has two parts: a spec, which the model fills in, and `make`, which turns it into files. This one writes a calendar file:

```python
from datetime import datetime
from pydantic import Field
from keystone.artifacts import ArtifactKind, ArtifactSpec, File, Made, Material, Name, Ref, file_name

class CalendarSpec(ArtifactSpec):
    title: str = Field(description="what the calendar holds, in a few words")
    source: Ref = Field(description="the held list of events, e.g. {p1.rows}")
    name: Name = Field(description="the column with the name of each event")
    starts: Name = Field(description="the column with the time it starts")

    def problems(self, material: Material):
        starts = material.grid(self.source, [self.name, self.starts]).column(self.starts)
        if starts.unit != "datetime":
            yield "starts", f"'{self.starts}' holds no times: name the column that says when each event starts"

class Calendar(ArtifactKind):
    name = "calendar"
    about = "events with their times as a calendar file (.ics) that calendar apps import"
    spec = CalendarSpec

    def make(self, spec: CalendarSpec, material: Material) -> Made:
        rows = material.grid(spec.source, [spec.name, spec.starts], sort=spec.starts).rows
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//My library//EN"]
        for n, row in enumerate(rows):
            at = datetime.fromisoformat(row[spec.starts]).strftime("%Y%m%dT%H%M%S")
            lines += ["BEGIN:VEVENT", f"UID:{n}@example.org", f"DTSTAMP:{at}Z", f"DTSTART:{at}",
                      f"SUMMARY:{row[spec.name]}", "END:VEVENT"]
        data = "\r\n".join([*lines, "END:VCALENDAR", ""]).encode()
        return Made(spec.title, [File(file_name(spec.title, "ics"), data)], record={"events": len(rows)})
```

```yaml
artifacts:
  kinds:
    calendar: {import: "my_library.calendar:Calendar"}
    slides: {enabled: false}          # a kind agents may not make
```

- `about` is what agents read to choose it. The descriptions of the fields are what the writer reads. `guide` can say more.
- `Ref` is a reference to something held, `Name` the name of a column: code reads them. Any other text is for readers, so figures typed in it are refused.
- `problems` says what is wrong and what to do about it. The writer gets it with the other checks. What `material` refuses, such as a column the list does not have, counts as one too.
- `material` reads what is held: `grid` for a list, `text` for a text with references filled in, `number` for a value as readers see it. `material.theme` and `material.brand` carry the project's look.
- `record` is what the answer may quote: `{art1.events}`.
- A field typed `Code` holds program text, in which braces are no references.
- `tried(spec, material)` may use what was made before it is handed over. What it returns as `unmet` goes back to the writer.
- `opt_in = True` keeps a kind off until a project names it under `artifacts.kinds`.
- A kind with `spec = None` needs no model: `make` gets the sources alone.

A plug-in package registers its kinds with `ARTIFACT_KINDS.register("name", MyKind)`.

## Files your own tools make

```python
from typing import Any
from keystone.artifacts import deliver
from keystone.core.run import current
from keystone.core.tooling import Runtime
from keystone.tools import ToolMeta, tool, view_of

@tool(meta=ToolMeta(kind="keystone", holds=True))
async def seating_plan(runtime: Runtime) -> Any:
    """Draw the seating plan of the reading room."""
    ctx = current(runtime)
    made = await deliver(ctx, "Seating plan", {"plan.pdf": draw_plan()}, record={"seats": 42})
    return view_of(ctx, made)[0]
```

It is kept, listed and served like the others. Any library, or a [data task](tools.md) in the sandbox, may have made the bytes; keystone then vouches for the figures in `record` only as far as your tool does.

## What it does not do yet

- Drawings by the model.
- A preview picture of Word, Excel and PowerPoint files; a PDF of slides.
- PDFs tagged for screen readers.
- Right-to-left and joined scripts in the running text of PDF reports. Charts and diagrams set them right, also inside a report.
