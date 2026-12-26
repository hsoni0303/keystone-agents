"""Charts. A model names the list, the columns and the form; code reads the values, says what the data can't be drawn
as, and puts what is left over into a note. `plan` gives a `Chart`, which `keystone.artifacts.drawing` draws and
clients can draw themselves."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from keystone.artifacts.kinds import ArtifactError, ArtifactSpec
from keystone.artifacts.material import DRAWN_FROM, Column, Grid, Material
from keystone.core.daynames import names_days, written
from keystone.core.display import Display, as_moment
from keystone.core.errors import KeystoneError
from keystone.core.units import addable, comparable, is_number, split
from keystone.core.words import phrase
from keystone.verify.schemas import Name, Ref, column_keys

Form = Literal["bars", "columns", "line", "stacked", "share", "scatter"]

MOST_BARS, MOST_COLUMNS, MOST_SERIES, MOST_PARTS, MOST_POINTS = 30, 36, 8, 6, 2_000
MOST_GROUPS_OF_POINTS = 3
OTHER = phrase("Other")
SMALLER_ONES, SOME_SHOWN = phrase("Other: {} smaller ones together."), phrase("{some} of {all} shown.")
INCOMPLETE, SPLIT_BY = phrase("{} without both figures left out."), phrase("{figure} by {group}")
_WITHOUT = re.compile(r"\b(?:without|except|excluding|besides|other than)\b", re.IGNORECASE)
_PERIOD = re.compile(r"^(\d{4})-(\d{2})$")


class ChartSpec(ArtifactSpec):
    """One chart. Rows and values are read from the held list by code."""

    form: Form = Field(description=(
        "bars: things compared, ranked. columns: a few periods or steps in their order. line: a course over time. "
        "stacked: a total and its parts over periods. share: the parts of one whole. scatter: how two measures go "
        "together"))
    title: str = Field(description="what the chart shows, in a few words, figures as references")
    source: Ref = Field(description="the held list, e.g. {q1.rows}")
    category: Name = Field(description="the column that names each bar, period, part or point")
    values: list[Name] = Field(min_length=1, max_length=MOST_SERIES, description=(
        "the column drawn; more than one only when they count the same thing in the same unit. scatter: two columns, "
        "across and up"))
    by: Name | None = Field(None, description="a column whose values become the series: one line or colour for each")
    sort: Name | None = Field(None, description="column to order by; '-' before it: from the most. Left out: bars from "
                                               "the most, periods in time")
    top: int | None = Field(None, ge=1, description="only this many, after sorting")
    note: str | None = Field(None, description="one line below the title, figures as references")

    def problems(self, material: Material) -> Iterator[tuple[str, str]]:
        try:
            plan(self, material)
        except KeystoneError as exc:
            yield "source" if isinstance(exc, ArtifactError) else "", exc.advice


@dataclass
class Series:
    name: str
    values: list[float | None]
    color: int | None
    """Its place in the palette; None: grey, for what is left over."""
    across: list[float] = field(default_factory=list)
    """Scatter: where each point stands across."""
    names: list[str] = field(default_factory=list)


@dataclass
class Chart:
    form: Form
    title: str
    note: str | None
    labels: list[str]
    series: list[Series]
    unit: str | None
    value_name: str
    positions: list[float] | None = None
    """Where each label stands on a line of time or numbers; None: evenly."""
    across_unit: str | None = None
    across_name: str = ""
    signed: bool = False
    """Gains and losses: each bar with its sign, in the colour of either."""
    remarks: list[str] = field(default_factory=list)
    """What code left out or folded, shown below the chart."""

    def beside(self) -> list[list[Series]]:
        """The series drawn side by side at each label: all of them, or its own one where no label has two, for then
        the colour only says which kind it is."""
        there = [[s for s in self.series if s.values[i] is not None] for i in range(len(self.labels))]
        return [at or self.series[:1] for at in there] if max(map(len, there), default=0) <= 1 else \
            [self.series] * len(self.labels)

    def data(self) -> dict[str, Any]:
        return asdict(self)

    def record(self) -> dict[str, Any]:
        return {"form": self.form, "series": len(self.series),
                "marks": sum(v is not None for s in self.series for v in s.values)}


def plan(spec: ChartSpec, material: Material) -> Chart:
    """The chart a spec asks for, from held values. Raises what is wrong with it."""
    measures = [v for v in spec.values if v]
    if spec.by and len(measures) > 1 and spec.form != "scatter":
        raise ArtifactError("`by` splits one column of values", fix="name one column in `values`, or leave `by` out")
    names = [spec.category, *measures, *([spec.by] if spec.by else [])]
    ranked = spec.form in ("bars", "share")
    grid = material.grid(spec.source, names, sort=spec.sort or (f"-{measures[0]}" if ranked else None),
                         top=None if spec.by or spec.form == "share" else spec.top)
    keys, _ = column_keys(names, grid.rows)
    label = _column(grid, keys[spec.category])
    values = [_column(grid, keys[v]) for v in measures]
    for column in values:
        if not column.numeric:
            raise ArtifactError(f"'{column.key}' has no numbers to draw", fix="name a column of figures in `values`")
    chart = Chart(spec.form, material.text(spec.title), material.text(spec.note) if spec.note else None, [], [],
                  values[0].unit, values[0].label)
    if spec.form == "scatter":
        _points(chart, grid, label, values, _column(grid, keys[spec.by]) if spec.by else None, material)
    else:
        if any(not comparable(values[0].unit, v.unit) or v.unit != values[0].unit for v in values):
            raise ArtifactError("columns in different units have no axis in common", fix="make a chart for each")
        _series(chart, grid, label, values, _column(grid, keys[spec.by]) if spec.by else None, spec, material)
        _fits(chart, label, material.display)
        _named_and_drawn(chart, spec, material)
        chart.signed = spec.form in ("bars", "columns") and len(chart.series) == 1 and values[0].signed
    if not grid.complete:
        chart.remarks.append(material.say(DRAWN_FROM, some=len(grid.rows), all=grid.total))
    elif spec.top and len(grid.rows) < grid.total:
        chart.remarks.append(material.say(SOME_SHOWN, some=len(grid.rows), all=grid.total))
    return chart


def _column(grid: Grid, key: str) -> Column:
    found = grid.column(key)
    if found is None:
        raise KeystoneError(f"no column '{key}'")
    return found


def moment_of(value: Any) -> datetime | None:
    """The time a label stands for: a date, or a month as 2026-04."""
    if isinstance(value, str) and (month := _PERIOD.match(value)):
        value = f"{value}-01" if 1 <= int(month[2]) <= 12 else value
    found = as_moment(value)
    if found is None or isinstance(found, datetime):
        return found.replace(tzinfo=None) if found else None
    return datetime(found.year, found.month, found.day)


def _in_time(chart: Chart, raw: list[Any], shown: list[str], label: Column, display: Display) -> list[str]:
    """Labels that are times or numbers get a place on their axis, in order; dates are written as short as they can
    be."""
    times = [moment_of(v) for v in raw]
    if raw and all(times):
        at = [t for t in times if t is not None]
        chart.positions = [t.timestamp() for t in at]
        months = all(t.day == 1 and not (t.hour or t.minute) for t in at)
        if months:
            years = all(t.month == 1 for t in at) and len(at) > 1
            shown = [written(t, "%Y" if years else display.month_format, display) for t in at]
    elif raw and label.numeric and all(is_number(v) for v in raw):
        chart.positions = [float(v) for v in raw]
        if split(label.unit)[0] == "number" and all(float(v).is_integer() and 1000 <= v < 3000 for v in raw):
            shown = [str(int(v)) for v in raw]
    return shown


def _series(chart: Chart, grid: Grid, label: Column, values: list[Column], by: Column | None, spec: ChartSpec,
            material: Material) -> None:
    raw: list[Any] = []
    shown: list[str] = []
    cells: dict[tuple[str, Any], float | None] = {}
    order: list[str] = []
    at_label = [c.key for c in grid.columns].index(label.key)
    at_by = [c.key for c in grid.columns].index(by.key) if by else 0
    for row, text in zip(grid.rows, grid.shown, strict=True):
        place = row[label.key]
        if place not in raw:
            raw.append(place)
            shown.append(text[at_label])
        for column in values:
            name = text[at_by] if by else column.label
            if name not in order:
                order.append(name)
            if (name, place) in cells:
                raise ArtifactError(f"there are several rows for {text[at_label]}"
                                    + (f" and {name}" if by else ""),
                                    fix="name the column that tells them apart in `by`, or get the list added up")
            cells[name, place] = float(row[column.key]) if is_number(row[column.key]) else None
    keep = list(range(len(raw)))
    shown = _in_time(chart, raw, shown, label, material.display)
    if chart.positions is None and spec.form == "line" and spec.sort not in (None, spec.category):
        raise ArtifactError("a line follows its periods, and these have no order of their own", fix=(
            "leave `sort` out, or draw bars"))
    if chart.positions is not None and (spec.form == "line" or (spec.sort is None and spec.form in (
            "columns", "stacked"))):  # a line runs through time, whatever the rows were chosen by
        keep.sort(key=lambda i: (chart.positions or [])[i])
    if by and spec.top:
        chart.remarks += [material.say(SOME_SHOWN, some=spec.top, all=len(keep))] if spec.top < len(keep) else []
        keep = keep[:spec.top]
    chart.labels = [shown[i] for i in keep]
    chart.positions = [chart.positions[i] for i in keep] if chart.positions is not None else None
    named = {name: [cells.get((name, raw[i])) for i in keep] for name in order}
    chart.series = _folded(chart, named, material)
    if by:
        chart.value_name = material.say(SPLIT_BY, figure=values[0].label, group=by.label.lower())
    if spec.form == "share":
        _parts(chart, spec.top, material)


def _folded(chart: Chart, named: dict[str, list[float | None]], material: Material) -> list[Series]:
    """A series for each name; more than there are colours for become one, where the values can be added."""
    if len(named) <= MOST_SERIES:
        return [Series(name, values, n) for n, (name, values) in enumerate(named.items())]
    if not addable(chart.unit, chart.unit):
        raise ArtifactError(f"{len(named)} series can't be told apart by colour", fix=(
            f"draw up to {MOST_SERIES}, or bars of one figure for each"))
    size = {name: sum(abs(v or 0) for v in values) for name, values in named.items()}
    kept = set(sorted(size, key=lambda n: -size[n])[:MOST_SERIES - 1])
    rest = [values for name, values in named.items() if name not in kept]
    chart.remarks.append(material.say(SMALLER_ONES, len(rest)))
    made = [Series(name, values, n) for n, (name, values) in
            enumerate((name, v) for name, v in named.items() if name in kept)]
    together = [sum(v for v in at if v is not None) if any(v is not None for v in at) else None
                for at in zip(*rest, strict=True)]
    return [*made, Series(material.say(OTHER), together, None)]


def _parts(chart: Chart, top: int | None, material: Material) -> None:
    """The parts of one whole as a series each, the smallest together."""
    pairs = [(name, v) for name, v in zip(chart.labels, chart.series[0].values, strict=True) if v]
    if any(v < 0 for _, v in pairs):
        raise ArtifactError("parts of a whole can't be below zero", fix="draw bars")
    kind = split(chart.unit)[0]
    whole = sum(v for _, v in pairs)
    if not (addable(chart.unit, chart.unit) or (kind == "percent" and 99 <= whole <= 101)):
        raise ArtifactError("these figures do not add up to a whole", fix="draw bars")
    most, rest = min(top or MOST_PARTS, MOST_PARTS), []
    if len(pairs) > most:
        large = sorted(range(len(pairs)), key=lambda i: -pairs[i][1])[:most - 1]
        pairs, rest = [pairs[i] for i in sorted(large)], [p for i, p in enumerate(pairs) if i not in large]
        chart.remarks.append(material.say(SMALLER_ONES, len(rest)))
    chart.series = [Series(n, [v], i) for i, (n, v) in enumerate(pairs)]
    if rest:
        chart.series.append(Series(material.say(OTHER), [sum(v for _, v in rest)], None))
    chart.labels, chart.positions = [chart.value_name], None


def _fits(chart: Chart, label: Column, display: Display) -> None:
    """Whether the form suits what there is to draw."""
    count, form = len(chart.labels), chart.form
    drawn = [v for s in chart.series for v in s.values if v is not None]
    if form == "share":
        if len(chart.series) < 2:
            raise ArtifactError("a share needs two parts or more", fix="give the figure in words")
        return
    if len(drawn) < 2:
        raise ArtifactError("there is only one value to draw", fix="give the figure in words")
    if form == "line":
        if chart.positions is None and not names_days(chart.labels, display) and \
                not all(re.search(r"\d", text) for text in chart.labels):
            raise ArtifactError(f"'{label.key}' has no order a line could follow", fix="draw bars")
        if count < 3:
            raise ArtifactError(f"a line needs three periods, there are {count}", fix="draw columns")
    elif form == "bars" and (bars := sum(map(len, chart.beside()))) > MOST_BARS:
        raise ArtifactError(f"{bars} bars are more than can be read", fix=(
            f"set `top` so that {MOST_BARS} are left"))
    elif form in ("columns", "stacked") and count > MOST_COLUMNS:
        raise ArtifactError(f"{count} columns are more than can be read", fix="draw a line, or set `top`")
    if form == "stacked":
        if len(chart.series) < 2:
            raise ArtifactError("a stack needs parts", fix="name the column of the parts in `by`, or draw columns")
        if not addable(chart.unit, chart.unit) or min(drawn) < 0:
            raise ArtifactError("these figures can't be stacked: they don't add up", fix="draw a line for each")


def _named_and_drawn(chart: Chart, spec: ChartSpec, material: Material) -> None:
    """Whether what the title names is there to see."""
    if chart.positions is not None or not (spec.top or spec.form == "share"):
        return
    drawn = {*chart.labels, *(s.name for s in chart.series)}
    rest = _WITHOUT.split(chart.title)[0]
    for name in sorted(drawn, key=len, reverse=True):
        rest = rest.replace(name, " ")
    for (name,) in material.grid(spec.source, [spec.category]).shown:
        if name not in drawn and len(name) > 2 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", rest):
            raise ArtifactError(f"the title names {name}, which the chart leaves out", fix=(
                "draw it too, or name only what is drawn"))


def _points(chart: Chart, grid: Grid, label: Column, values: list[Column], by: Column | None,
            material: Material) -> None:
    if len(values) != 2:
        raise ArtifactError("a scatter needs two columns in `values`: across and up")
    across, up = values
    chart.unit, chart.value_name = up.unit, up.label
    chart.across_unit, chart.across_name = across.unit, across.label
    keys = [c.key for c in grid.columns]
    groups: dict[str, Series] = {}
    left_out = 0
    for row, text in zip(grid.rows, grid.shown, strict=True):
        x, y = row[across.key], row[up.key]
        if not (is_number(x) and is_number(y)):
            left_out += 1
            continue
        name = text[keys.index(by.key)] if by else up.label
        group = groups.setdefault(name, Series(name, [], len(groups)))
        group.across.append(float(x))
        group.values.append(float(y))
        group.names.append(text[keys.index(label.key)])
    if len(groups) > MOST_GROUPS_OF_POINTS:
        raise ArtifactError(f"{len(groups)} groups of points can't be told apart", fix=(
            f"leave `by` out, or use a list with {MOST_GROUPS_OF_POINTS}"))
    points = sum(len(g.values) for g in groups.values())
    if not 3 <= points <= MOST_POINTS:
        raise ArtifactError(f"a scatter shows 3 to {MOST_POINTS:,} points, there are {points}")
    if left_out:
        chart.remarks.append(material.say(INCOMPLETE, left_out))
    chart.series = list(groups.values())
