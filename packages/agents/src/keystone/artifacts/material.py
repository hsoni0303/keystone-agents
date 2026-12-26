"""What an artifact is made of: held figures and lists, read by reference and written the way answers write them."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from keystone.artifacts.config import Brand, Theme
from keystone.core.display import DEFAULT_DISPLAY, Display, figure
from keystone.core.errors import KeystoneError
from keystone.core.pack import Labels
from keystone.core.references import Resolved, is_whole, list_info, list_meanings, resolve, unit_of, unresolved_reason
from keystone.core.render import render
from keystone.core.results import Result, Results
from keystone.core.sources import origins
from keystone.core.units import TIME_KINDS, is_number, split
from keystone.core.words import phrase
from keystone.verify.numbers import TypedFigure
from keystone.verify.schemas import column_keys

if TYPE_CHECKING:
    from keystone.artifacts.trying import Browser

SOURCE, READ, NOTE = phrase("Source"), phrase("Read"), phrase("Note")
ROWS_SHOWN, DRAWN_FROM = phrase("{some} of {all} rows"), phrase("Drawn from {some} of {all} rows.")


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    unit: str | None
    numeric: bool
    signed: bool = False
    meaning: str | None = None
    """Said to readers where the project marks the column (`explain`)."""

    @property
    def is_time(self) -> bool:
        return split(self.unit)[0] in TIME_KINDS


@dataclass
class Grid:
    """A held list as a table: raw values, and the same as readers see them."""

    ref: str
    columns: list[Column]
    rows: list[dict[str, Any]]
    shown: list[list[str]]
    total: int
    complete: bool
    result: Result
    on_purpose: bool = False
    """The first rows of a whole list, asked for as such. One that its source cut is not that."""

    def column(self, key: str) -> Column | None:
        return next((c for c in self.columns if c.key == key), None)


@dataclass
class Material:
    results: Results
    display: Display = field(default_factory=lambda: DEFAULT_DISPLAY)
    labels: Labels | None = None
    theme: Theme = field(default_factory=Theme)
    brand: Brand = field(default_factory=Brand)
    sources: list[str] = field(default_factory=list)
    """The references the artifact was asked to be made from."""
    max_rows: int = 100_000
    title: str = ""
    """What it is to be called, for a kind that has no spec."""
    typed: Callable[[str], list[tuple[TypedFigure, str]]] = lambda _: []
    """The figures typed in a text for readers, each with what is wrong with it. Known while a draft is checked."""
    asked: str = ""
    """What its writer was asked for. Known while a draft is checked."""
    browser: Browser | None = None
    """What opens pages to try them, where the project has it."""

    def text(self, template: str) -> str:
        """A text with every reference filled in."""
        return render(template, self.results, self.display).text

    def say(self, phrase: str, *values: Any, **named: Any) -> str:
        """Words of code's own as the project says them, numbers in them written as counts."""
        def shown(value: Any) -> Any:
            return self.number(value, "count") if is_number(value) else value

        return self.display.say(phrase, *map(shown, values), **{name: shown(v) for name, v in named.items()})

    def number(self, value: Any, unit: str | None, *, short: bool = False) -> str:
        return figure(value, unit, self.display, 3 if short else None)

    @property
    def language(self) -> str:
        """The language of the file, as PDF and HTML name one: en-GB."""
        return self.display.locale.replace("_", "-")

    def found(self, ref: str) -> Resolved:
        found = resolve(ref, self.results)
        if found is None:
            raise KeystoneError(unresolved_reason(ref, self.results))
        return found

    def grid(self, ref: str, columns: Sequence[str] | None = None, *, sort: str | None = None,
             top: int | None = None) -> Grid:
        """A held list, with the columns asked for, in the order asked for (`-amount`: from the most)."""
        found = self.found(ref)
        if isinstance(found.value, dict):
            lists = [k for k, v in found.value.items() if isinstance(v, list) and v and isinstance(v[0], dict)]
            found = self.found(f"{found.ref}.{lists[0]}") if len(lists) == 1 else found
        rows = found.value if isinstance(found.value, list) else None
        if not rows or not all(isinstance(r, dict) for r in rows):
            raise KeystoneError(f"{{{found.ref}}} is no list of rows", fix="name a held list such as {q1.rows}")
        wanted = list(columns or dict.fromkeys(k for r in rows for k, v in r.items() if not isinstance(v, dict | list)))
        keys, unknown = column_keys([*wanted, *([sort.lstrip("-")] if sort else [])], rows)
        if unknown:
            there = ", ".join(dict.fromkeys(str(k) for r in rows for k in r))
            raise KeystoneError(f"{{{found.ref}}} has no column {', '.join(unknown)}", fix=f"it has: {there}")
        if sort and top and not is_whole(found, top=("-" if sort.startswith("-") else "") + keys[sort.lstrip("-")]):
            raise KeystoneError(f"{{{found.ref}}} was cut by its source, so which rows come first is not known",
                                fix="get the list ranked by its source, or whole")
        info = list_info(found)
        if top and not sort and len(rows) > top and not (info is not None and info.first):
            raise KeystoneError(f"which {top} of the {len(rows)} rows of {{{found.ref}}} is not said", fix=(
                "name the column they are to be ordered by in `sort`, '-' before it: from the most"))
        order = list(enumerate(rows))
        if sort:
            by = keys[sort.lstrip("-")]
            held = [(i, r) for i, r in order if r.get(by) is not None]
            order = sorted(held, key=lambda ir: _sortable(ir[1][by]), reverse=sort.startswith("-")) + \
                [(i, r) for i, r in order if r.get(by) is None]
        shown = order[:top] if top else order
        made = [self._column(found, keys[c], [r for _, r in order]) for c in dict.fromkeys(wanted)]
        return Grid(ref=found.ref, columns=made, rows=[{c.key: r.get(c.key) for c in made} for _, r in shown],
                    shown=[[self.cell(r.get(c.key), unit_of(found.result, [*found.path, i, c.key]), c) for c in made]
                           for i, r in shown],
                    total=(info.total if info is not None and info.total is not None else len(rows)),
                    complete=(info is None or info.complete), result=found.result,
                    on_purpose=info is not None and info.first is not None)

    def _column(self, found: Resolved, key: str, rows: list[dict[str, Any]]) -> Column:
        label = self.labels.columns.get(key) if self.labels else None
        values = [r[key] for r in rows if r.get(key) is not None]
        name = (label.label if label else None) or key.replace("_", " ").strip().capitalize()
        return Column(key, name, unit_of(found.result, [*found.path, 0, key]),
                      bool(values) and all(is_number(v) for v in values), signed=bool(label and label.signed),
                      meaning=list_meanings(found, [key]).get(key) if label and label.explain else None)

    def cell(self, value: Any, unit: str | None, column: Column) -> str:
        if value is None:
            return self.display.null
        known = self.labels.columns.get(column.key) if self.labels else None
        if known is not None and (name := known.values.get(str(value))):
            return name
        return self.number(value, unit)

    def source_rows(self, refs: Sequence[str]) -> list[tuple[str, Any, str | None]]:
        """Where what the references name came from and when it was read, with what is to be known about it."""
        return [row for result in origins(refs, self.results) for row in self._source(result)]

    def firsts(self, refs: Sequence[str]) -> list[str]:
        """What is said of the lists among these that are the first rows of a longer one."""
        infos = [info for ref in refs if (info := list_info(self.found(ref))) is not None and info.first is not None]
        return [self.say(ROWS_SHOWN, some=i.returned, all=i.total) for i in infos if not i.complete]

    def source_lines(self, refs: Sequence[str]) -> list[str]:
        """The same, a line for each source."""
        return list(dict.fromkeys(", ".join(self.number(value, unit) for _, value, unit in self._source(result))
                                  for result in origins(refs, self.results)))

    def _source(self, result: Result) -> list[tuple[str, Any, str | None]]:
        name = result.origin or (result.source or result.kind).replace("_", " ").strip()
        read = [(self.say(READ), result.measured_at, "datetime")] if result.measured_at is not None else []
        return [(self.say(SOURCE), name[:1].upper() + name[1:], None), *read,
                *((self.say(NOTE), self.text(caveat), None) for caveat in result.caveats)]


def _sortable(value: Any) -> tuple[int, Any]:
    return (0, float(value)) if is_number(value) else (1, str(value).casefold())
