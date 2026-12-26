"""The app kind: a small page that works in a browser, made in a chat. A model writes its code; the data in it is put in
by code, from held lists and figures. Off until a project names it:

```yaml
artifacts:
  browser: docker             # try each page in a browser before it is handed over (`keystone computer build`)
  kinds:
    app: {enabled: true}
```
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from typing import Annotated, ClassVar

from pydantic import Field, StringConstraints

from keystone.artifacts import markup
from keystone.artifacts.kinds import ARTIFACT_KINDS, ArtifactKind, ArtifactSpec, File, Made, file_name
from keystone.artifacts.maker import Artifacts
from keystone.artifacts.material import Grid, Material
from keystone.artifacts.page_data import Given, data_of
from keystone.artifacts.pages import App, build
from keystone.artifacts.trying import tried
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED, Resolved
from keystone.verify.protocols import Grading, Issue
from keystone.verify.schemas import Code, Name, Ref

DataName = Annotated[str, StringConstraints(pattern=r"^[a-z][A-Za-z_]{0,39}$")]


class DataSpec(ArtifactSpec):
    """A held list or figure the page works with. Code puts it in."""

    name: Annotated[DataName, Name.__metadata__[0]] = Field(description=(
        "what the page calls it, letters only: `loans` is data.loans"))
    source: Ref = Field(description="the held list or figure, e.g. {q1.rows} or {q1.total}")
    columns: list[Name] | None = Field(None, description="of a list, the columns the page needs; none: all")
    sort: Name | None = Field(None, description="of a list, the column to order by; '-' before it: from the most")


class AppSpec(ArtifactSpec):
    title: str = Field(description="what the page is, in a few words, without figures: it stands above the page")
    data: list[DataSpec] = Field(min_length=1, max_length=12, description="the data the page works with")
    body: Code = Field(description="the HTML inside the page's body, without scripts, styles and event attributes")
    script: Code = Field(description="the JavaScript of the page. It runs once, when `body` is there")
    styles: Code = Field("", description="CSS, on top of a plain look that is there already")
    does: str = Field(description="in one sentence and without figures, what a reader can do on the page: whoever "
                                  "asked for it is told so")
    caveats: list[str] = Field(default_factory=list, description="what a reader must know about the data")

    def given(self, material: Material) -> list[Given]:
        return [Given(d.name, held(d, material)) for d in self.data]

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        for name, times in Counter(d.name for d in self.data).items():
            if times > 1:
                yield "data", f"'{name}' is declared {times} times"
        if BRACED.search(self.title):
            yield "title", "a figure in it would be wrong once newer data is shown: leave it to the page"
        lists: dict[str, list[str]] = {}
        figures: list[str] = []
        for n, one in enumerate(self.data):
            try:
                there = held(one, material)
            except KeystoneError as exc:
                yield f"data[{n}]", exc.advice
                figures.append(one.name)
                continue
            if isinstance(there, Grid):
                lists[one.name] = [c.key for c in there.columns]
            else:
                figures.append(one.name)
        yield from (("does", why) for why in _in_text(self.does, [], material))
        yield from (("styles", why) for why in markup.in_styles(self.styles))
        yield from (("script", why) for why in markup.in_script(self.script, figures, lists))
        read = markup.Body(self.body)
        yield from (("body", why) for why in read.wrong)
        yield from (("body", why) for why in markup.never_filled(read.empty, self.script, self.styles))
        for text in read.texts:
            yield from (("body", why) for why in _in_text(text, figures, material))


def held(one: DataSpec, material: Material) -> Grid | Resolved:
    """What a page is to get: a figure, or a whole list."""
    found = material.found(one.source)
    if not isinstance(found.value, dict | list):
        return found
    grid = material.grid(one.source, one.columns, sort=one.sort)
    if not (grid.complete or grid.on_purpose):
        raise KeystoneError(f"{{{grid.ref}}} holds {len(grid.rows):,} of {grid.total:,} rows, and a page that filters "
                            "and adds up would look as if it had them all", fix="get the whole list first")
    return grid


def _in_text(text: str, figures: list[str], material: Material) -> Iterator[str]:
    for name in BRACED.findall(text):
        if name not in figures:
            yield (f"{{{name}}} in “{text[:60]}” is no figure declared in `data`: declare it there under a name, and "
                   "write {that_name}")
    for typed, why in material.typed(BRACED.sub("", text)):
        yield (f"'{typed.text}' in “{text[:60]}” is typed: {why}. Take it from `data`, or let the reader enter it in a "
               "field")


GUIDE = """\
The page has one job. Build the least that does it well: a line that says what is shown, the fields to choose with, \
the result. It must work on a telephone.
In `script` you have, and need nothing else:
- data.<name>: of a list its rows, an array (data.loans.map(…)), each an object with the list's own columns \
(row.branch, row.loans), figures as numbers and days as "2026-08-31"; of a figure its value. Compare and group by \
these, never by a text made from them.
- show(value, "loans.fines"): a value of that column, or one worked out from it, as readers see it, with its unit; a \
day of show(row.day, "loans.day") as they write days. \
show(data.total, "total") for a figure, show(rows.length) for a count. For a figure you work out whose unit no column \
has, name the unit: show(x, "percent"), "points", "days" or "number". Write every figure with it, and words that fit \
any number: "Loans: 1", not "1 loans".
- sum(rows, "loans.fines"): the total of a column over these rows. Use it for every total.
- label("loans.fines"): what the column is called.
- bars(rows, "loans.branch", "loans.fines"): an element with a bar for each row, its name and its figure. Rows you \
worked out need the same two columns: {branch: …, fines: …}. Draw no chart by hand that this one can show.
In the text of `body`, {total} is the declared figure `total`.
Every figure a reader sees comes from `data`; none is typed into the page, not even in a text or a list of choices. \
Fill choices from the data: [...new Set(data.loans.map(r => r.branch))].
Put texts in with textContent, and listen with addEventListener. Draw once at the end of the script, and again after \
each change. Say so when no row is left.
Nothing can be loaded, sent, stored or opened. The title above the page, and below it where the data comes from and \
when it was read, are put in by code: leave them out.
To correct `script`, `body` or `styles` with edit_report, send only what changes in it: \
{"script": [{"replace": "a part that stands there once", "with": "what comes in its place"}]}."""


@ARTIFACT_KINDS.register("app")
class AppKind(ArtifactKind):
    name = "app"
    about = ("a small page that works in a browser (.html), with the data in it: to filter, search, sort, compare and "
             "add up held lists. For somebody who wants to try things out in the data, or asks for a page, a tool or "
             "an app")
    guide: ClassVar[str] = GUIDE
    spec = AppSpec
    opt_in = True

    def __init__(self, max_bytes: int = 3_000_000) -> None:
        self.max_bytes = max_bytes
        """The largest page that is made: all of its data is in it."""

    def app(self, spec: AppSpec, material: Material) -> App:
        given = spec.given(material)
        refs = [d.source for d in spec.data]
        notes = [material.text(c) for c in spec.caveats]
        return App(title=spec.title, body=spec.body, script=spec.script, styles=spec.styles,
                   data=data_of(material, given), sources=sources_of(material, refs, notes), theme=material.theme,
                   lang=material.language)

    def make(self, spec: AppSpec, material: Material) -> Made:
        app = self.app(spec, material)
        lists = [{"name": name, "rows": len(one["rows"])} for name, one in app.data["lists"].items()]
        page = build(app).encode()
        return Made(spec.title, [File(file_name(spec.title, "html"), page)],
                    {"does": spec.does, "lists": lists, "figures": len(app.data["figures"])})

    async def tried(self, spec: AppSpec, material: Material) -> Grading:
        app = self.app(spec, material)
        size = len(build(app).encode())
        if size > self.max_bytes:
            return Grading(unmet=[Issue("artifact", "data", (
                f"the page would have {size:,} bytes, and {self.max_bytes:,} are allowed: name only the `columns` it "
                "needs, or a list that is already summed up"))])
        return await tried(app, material)


def has_pages(artifacts: Artifacts) -> bool:
    """Whether agents may make small web apps here."""
    return any(isinstance(kind, AppKind) for kind in artifacts.kinds.values())


def sources_of(material: Material, refs: list[str], notes: list[str]) -> list[str]:
    """The lines below a page: where its data comes from and when it was read, then what is to be known about it."""
    where = material.source_lines([re.sub(r"[{}]", "", r) for r in refs])
    return list(dict.fromkeys([*where, *material.firsts(refs), *notes]))
