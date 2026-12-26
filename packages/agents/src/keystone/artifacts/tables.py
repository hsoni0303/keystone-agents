"""The spreadsheet kinds: a plain export of held lists, and a workbook that is laid out for reading."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from pydantic import Field

from keystone.artifacts.kinds import (
    ARTIFACT_KINDS,
    ArtifactError,
    ArtifactKind,
    ArtifactSpec,
    File,
    Made,
    file_name,
)
from keystone.artifacts.material import NOTE, ROWS_SHOWN, Grid, Material
from keystone.artifacts.sheets import Book, csv_file
from keystone.core.errors import KeystoneError
from keystone.core.units import addable
from keystone.core.words import phrase
from keystone.verify.schemas import Figure, Name, Ref

EXPORT, SOURCES, SUMMARY = phrase("Export"), phrase("Sources"), phrase("Summary")
"""A title for lists that were given none, and the names of the sheets code makes."""
MOST_FIRST = 6


@ARTIFACT_KINDS.register("export")
class Export(ArtifactKind):
    name = "export"
    about = ("whole held lists as spreadsheet files (.xlsx and .csv), every row and column as it is held: for "
             "somebody who wants the data itself. Name the lists in `sources`")

    def make(self, spec: Any, material: Material) -> Made:
        grids = [material.grid(ref) for ref in material.sources]
        if not grids:
            raise ArtifactError("an export needs a held list", fix="name it in `sources`, e.g. q1.rows")
        for grid in grids:
            if not (grid.complete or grid.on_purpose):
                raise ArtifactError(f"{{{grid.ref}}} holds {len(grid.rows):,} of {grid.total:,} rows, so a file of it "
                                    "would look whole and not be", fix="get the whole list first, then export that")
            if len(grid.rows) > material.max_rows:
                raise ArtifactError(f"{{{grid.ref}}} has {len(grid.rows):,} rows; {material.max_rows:,} are allowed")
        title = material.title or material.say(EXPORT)
        book = Book(material)
        names = [book.table(title if len(grids) == 1 else (g.result.source or g.ref), g) for g in grids]
        shown = [(material.say(NOTE), said, None) for said in material.firsts(material.sources)]
        book.facts(material.say(SOURCES), title, [*material.source_rows(material.sources), *shown])
        files = [File(file_name(title, "xlsx"), book.finish())]
        files += [File(file_name(title, "csv", n if len(grids) > 1 else None), csv_file(g, material.display))
                  for n, g in enumerate(grids, 1)]
        return Made(title, files, {"lists": [_measured(n, g) for n, g in zip(names, grids, strict=True)]})


def _measured(name: str, grid: Grid) -> dict[str, Any]:
    return {"name": name, "rows": len(grid.rows), "columns": len(grid.columns)}


class SheetSpec(ArtifactSpec):
    name: str = Field(description="the sheet's name, up to 31 characters")
    source: Ref = Field(description="the held list, e.g. {q1.rows}; code fills in the rows")
    columns: list[Name] | None = Field(None, description="the list's own columns to show, in order; none: all")
    sort: Name | None = Field(None, description="column to order by; '-' before it: from the most")
    top: int | None = Field(None, ge=1, description="only this many rows, after sorting")
    totals: list[Name] = Field(default_factory=list, description="columns to add up below the rows")
    note: str | None = Field(None, description="one line above the rows: what they are, figures as references")


class WorkbookSpec(ArtifactSpec):
    title: str
    figures: list[Figure] = Field(default_factory=list, description="the figures to see first, on a summary sheet")
    notes: list[str] = Field(default_factory=list, description="lines of the summary sheet, figures as references")
    sheets: list[SheetSpec] = Field(min_length=1, max_length=12)
    caveats: list[str] = Field(default_factory=list, description="what a reader must know about the data")

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        if len(self.figures) + len(self.notes) > MOST_FIRST:
            yield "figures", (f"the first sheet is read at a glance: {MOST_FIRST} lines at most, figures and notes "
                              "together")
        for n, sheet in enumerate(self.sheets):
            at = f"sheets[{n}]"
            try:
                grid = _grid(sheet, material)
            except KeystoneError as exc:
                yield f"{at}.source", exc.advice
                continue
            for name in sheet.totals:
                column = next((c for c in grid.columns if name in (c.key, c.label)), None)
                if column is None:
                    yield f"{at}.totals", f"'{name}' is not a column of this sheet"
                elif not (column.numeric and addable(column.unit, column.unit)):
                    yield f"{at}.totals", f"'{name}' ({column.unit or 'text'}) can't be added up: leave it out"


def _grid(sheet: SheetSpec, material: Material) -> Grid:
    return material.grid(sheet.source, sheet.columns, sort=sheet.sort, top=sheet.top)


@ARTIFACT_KINDS.register("workbook")
class Workbook(ArtifactKind):
    name = "workbook"
    about = ("a spreadsheet laid out for reading (.xlsx): chosen columns, sorted, with totals, a summary sheet and "
             "the sources: for somebody who will work with the figures")
    guide = ("One sheet for each list that answers something; not every list there is. Choose and order the columns "
             "a reader needs: what a row is comes first, the figure it is about next. Sort by what matters. Add "
             "`totals` for amounts and counts only, never for rates or prices.")
    spec = WorkbookSpec

    def make(self, spec: WorkbookSpec, material: Material) -> Made:
        book = Book(material)
        title = material.text(spec.title)
        cited = [f.ref for f in spec.figures] + [s.source for s in spec.sheets]
        found = [(f.label, material.found(f.ref)) for f in spec.figures]
        summary: list[tuple[str, Any, str | None]] = [(label, f.value, f.unit) for label, f in found]
        summary += [("", material.text(line), None) for line in spec.notes]
        summary += [(material.say(NOTE), material.text(line), None) for line in spec.caveats]
        grids = [_grid(sheet, material) for sheet in spec.sheets]
        summary += dict.fromkeys((c.label, c.meaning, None) for grid in grids for c in grid.columns if c.meaning)
        book.facts(material.say(SUMMARY), title, [*summary, *material.source_rows(cited)])
        measured = []
        for sheet, grid in zip(spec.sheets, grids, strict=True):
            above = [material.text(sheet.note)] if sheet.note else []
            if len(grid.rows) < grid.total:
                above.append(material.say(ROWS_SHOWN, some=len(grid.rows), all=grid.total))
            keys = [c.key for c in grid.columns if c.key in sheet.totals or c.label in sheet.totals]
            measured.append(_measured(book.table(sheet.name, grid, totals=keys, above=above), grid))
        return Made(title, [File(file_name(title, "xlsx"), book.finish())], {"sheets": measured})
