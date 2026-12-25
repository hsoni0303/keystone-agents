"""Held lists as spreadsheet files. Values stay values (numbers, dates) with a format of their unit, text is always
text, and a finished workbook is read back and compared with what was to be in it."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import xlsxwriter
from python_calamine import CalamineWorkbook
from xlsxwriter.utility import xl_rowcol_to_cell
from xlsxwriter.worksheet import Worksheet

from keystone.artifacts.canvas import SOFT
from keystone.artifacts.content import clean
from keystone.artifacts.material import Column, Grid, Material
from keystone.core.display import Display, as_moment
from keystone.core.errors import KeystoneError
from keystone.core.units import TIME_KINDS, is_number, split
from keystone.core.words import phrase

LONGEST_TEXT = 32_767
MOST_ROWS = 1_048_000
MOST_DIGITS = 15
"""Spreadsheets keep 15 digits of a number; a longer one is an identifier and is written as text."""
SUM_OF_SHOWN = 109
"""SUBTOTAL's sum over rows a filter leaves in."""
A4, LETTER = 9, 1
"""The numbers of these papers in a spreadsheet file."""
UPRIGHT = 95
"""How many characters wide a printed sheet may be before it is turned on its side."""
TOTAL, SHEET = phrase("Total of the rows shown"), phrase("Sheet")
TIME_PARTS = {"%d": "dd", "%-d": "d", "%e": "d", "%a": "ddd", "%A": "dddd", "%m": "mm", "%-m": "m", "%b": "mmm",
              "%B": "mmmm", "%y": "yy", "%Y": "yyyy", "%H": "hh", "%-H": "h", "%I": "hh", "%-I": "h", "%p": "AM/PM",
              "%M": "mm", "%S": "ss", "%Z": "", "%z": "", "%%": '"%"'}
_STARTS_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def cell_value(value: Any, shown: str, column: Column, display: Display) -> Any:
    """A held value as a cell holds it: a number, a date, or text."""
    if value is None:
        return None
    if is_number(value):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value if abs(value) < 10 ** MOST_DIGITS else str(value)
    if column.is_time and (when := as_moment(value)) is not None:
        if isinstance(when, datetime) and when.tzinfo is not None:
            when = when.astimezone(ZoneInfo(display.timezone)).replace(tzinfo=None)
        if when.year >= 1900:
            return when
    text = json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, dict | list) else shown
    return clean(text).replace("\r\n", "\n").replace("\r", "\n")[:LONGEST_TEXT]


def number_format(unit: str | None, display: Display) -> str:
    """The spreadsheet format that shows a figure of this unit."""
    kind, detail = split(unit)
    decimals = display.decimals.get(kind, display.decimals.get("number", 2))
    places = "." + "0" * decimals if decimals else ""
    if kind in TIME_KINDS:
        return time_format(display.date_format if kind == "date" else display.datetime_format)
    if kind == "money":
        mark = display.mark(detail)
        return f'"{mark}"#,##0{places};-"{mark}"#,##0{places}'
    if kind == "percent":
        return f'0{places}"%"'
    if kind == "quantity" and detail:
        return f'#,##0.{"#" * max(decimals, 1)}" {display.quantity_words.get(detail, detail)}"'
    return "#,##0" if kind in ("count", "days") else "General"


def time_format(form: str) -> str:
    """A format of `strftime` as spreadsheets write one. They hold no time zone, and one with a part they don't know
    (the day of the year, a week's number) gives the day as ISO 8601 writes it."""
    parts = re.findall(r"%-?.|[^%]+", form)
    if any(part[0] == "%" and part not in TIME_PARTS for part in parts):
        return "yyyy-mm-dd"
    return "".join(TIME_PARTS[part] if part[0] == "%" else re.sub(r"([^\W\d_]+)", r'"\1"', part)
                   for part in parts).strip()


def heading(column: Column) -> str:
    """A column's label with what its numbers count, for a file that has no formats."""
    kind, detail = split(column.unit)
    unit = "%" if kind == "percent" else detail
    return f"{column.label} ({unit})" if unit and column.numeric else column.label


def csv_file(grid: Grid, display: Display) -> bytes:
    """A list as CSV. Text that a spreadsheet would run as a formula gets an apostrophe before it."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([_safe(heading(c)) for c in grid.columns])
    for raw, shown in zip(grid.rows, grid.shown, strict=True):
        writer.writerow([_plain(cell_value(raw[c.key], text, c, display), c)
                         for c, text in zip(grid.columns, shown, strict=True)])
    return out.getvalue().encode("utf-8-sig")


def _safe(text: str) -> str:
    return "'" + text if text.startswith(_STARTS_FORMULA) else text


def _plain(value: Any, column: Column) -> Any:
    if isinstance(value, datetime):
        return value.date().isoformat() if split(column.unit)[0] == "date" else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return _safe(value) if isinstance(value, str) else value


def sheet_name(name: str, taken: set[str], unnamed: str = SHEET) -> str:
    """A name spreadsheets accept: 31 characters, none of []:*?/\\, used once."""
    base = re.sub(r"[\[\]:*?/\\]", " ", clean(name)).strip(" '")[:31] or unnamed
    free, n = base, 1
    while free.casefold() in taken or free.casefold() == "history":
        n += 1
        free = f"{base[:31 - len(str(n)) - 1]} {n}"
    taken.add(free.casefold())
    return free


@dataclass
class Book:
    """A workbook being written, and what is expected to be found in it."""

    material: Material
    expected: dict[str, list[list[Any]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._out = io.BytesIO()
        self._book = xlsxwriter.Workbook(self._out, {
            "in_memory": True, "strings_to_formulas": False, "strings_to_urls": False, "strings_to_numbers": False})
        self._formats: dict[tuple[tuple[str, Any], ...], Any] = {}
        self._taken: set[str] = set()

    def format(self, **properties: Any) -> Any:
        key = tuple(sorted(properties.items()))
        if key not in self._formats:
            self._formats[key] = self._book.add_format(properties)
        return self._formats[key]

    def sheet(self, name: str) -> tuple[str, Worksheet]:
        name = sheet_name(name, self._taken, self.material.say(SHEET))
        self.expected[name] = []
        made = self._book.add_worksheet(name)
        made.set_paper(LETTER if self.material.theme.page == "letter" else A4)
        made.fit_to_pages(1, 0)
        return name, made

    def table(self, name: str, grid: Grid, *, totals: list[str] | None = None, above: list[str] | None = None) -> str:
        """A sheet with one list: text lines, headings that stay in view, filters, rows, and totals that follow the
        filter."""
        if len(grid.rows) > MOST_ROWS:
            raise KeystoneError(f"{len(grid.rows):,} rows do not fit on a sheet", fix="ask for fewer")
        name, sheet = self.sheet(name)
        display = self.material.display
        for line in above or []:
            self._row(name, sheet, [line], [self.format(font_color=SOFT)])
        if above:
            self._row(name, sheet, [], [])
        top = len(self.expected[name])
        sides: list[dict[str, Any]] = [
            {"align": "right"} if column.numeric else
            {"align": "left", "indent": 1 if n and grid.columns[n - 1].numeric else 0}
            for n, column in enumerate(grid.columns)]
        self._row(name, sheet, [c.label for c in grid.columns],
                  [self.format(bold=True, bottom=1, text_wrap=True, valign="top",
                               font_color=self.material.theme.accent, **side) for side in sides])
        formats = [self.format(num_format=number_format(c.unit, display), **side) if c.numeric or c.is_time
                   else self.format(**side) for c, side in zip(grid.columns, sides, strict=True)]
        for raw, shown in zip(grid.rows, grid.shown, strict=True):
            self._row(name, sheet, [cell_value(raw[c.key], text, c, display)
                                    for c, text in zip(grid.columns, shown, strict=True)], formats)
        last = len(self.expected[name]) - 1
        sheet.freeze_panes(top + 1, 1 if len(grid.columns) > 3 else 0)
        sheet.repeat_rows(top)
        if grid.rows:
            sheet.autofilter(top, 0, last, len(grid.columns) - 1)
        across = 0.0
        for n, column in enumerate(grid.columns):
            longest = max([len(s[n]) for s in grid.shown[:500]] + [len(column.label) * 0.7 + 3])
            wide = min(max(longest + 2, 9), 60)
            sheet.set_column(n, n, wide)
            across += wide
        if across > UPRIGHT:
            sheet.set_landscape()
        if totals and grid.rows:
            self._totals(name, sheet, grid, set(totals), top + 1, last)
        return name

    def _row(self, name: str, sheet: Worksheet, values: list[Any], formats: list[Any]) -> None:
        at = len(self.expected[name])
        for n, value in enumerate(values):
            style = formats[n]
            if value is None:
                continue
            if isinstance(value, str):
                sheet.write_string(at, n, value, style)
            elif isinstance(value, datetime | date):
                sheet.write_datetime(at, n, value, style)
            else:
                sheet.write_number(at, n, value, style)
        self.expected[name].append(values)

    def _totals(self, name: str, sheet: Worksheet, grid: Grid, keys: set[str], first: int, last: int) -> None:
        at = last + 2
        cells: list[Any] = [None] * len(grid.columns)
        for n, column in enumerate(grid.columns):
            style: dict[str, Any] = {"bold": True, "top": 1}
            if column.key in keys:
                total = math.fsum(r[column.key] for r in grid.rows if is_number(r[column.key]))
                span = f"{xl_rowcol_to_cell(first, n)}:{xl_rowcol_to_cell(last, n)}"
                sheet.write_formula(at, n, f"=SUBTOTAL({SUM_OF_SHOWN},{span})",
                                    self.format(**style, num_format=number_format(column.unit,
                                                                                  self.material.display)), total)
                cells[n] = total
            elif n == 0:
                cells[n] = self.material.say(TOTAL)
                sheet.write_string(at, n, cells[n], self.format(**style))
        self.expected[name] += [[], cells]

    def facts(self, name: str, title: str, rows: list[tuple[str, Any, str | None]]) -> None:
        """A sheet of single facts: a label, and a figure with its unit or a text."""
        name, sheet = self.sheet(name)
        self._row(name, sheet, [title], [self.format(bold=True, font_size=14, font_color=self.material.theme.accent)])
        self._row(name, sheet, [], [])
        wrap = self.format(text_wrap=True, valign="top")
        for label, value, unit in rows:
            shown = self.material.number(value, unit)
            column = Column("", label, unit, is_number(value))
            style = self.format(num_format=number_format(unit, self.material.display), align="left", valign="top") \
                if unit is not None or is_number(value) else wrap
            self._row(name, sheet, [label or None, cell_value(value, shown, column, self.material.display)],
                      [wrap, style])
        sheet.set_column(0, 0, 34)
        sheet.set_column(1, 1, 80)

    def finish(self) -> bytes:
        """The file, once what is in it is what was to be in it."""
        self._book.close()
        data = self._out.getvalue()
        compare(data, self.expected)
        return data


def compare(data: bytes, expected: dict[str, list[list[Any]]]) -> None:
    """Refuse a workbook whose cells are not the ones that were to be written."""
    book = CalamineWorkbook.from_filelike(io.BytesIO(data))
    if book.sheet_names != list(expected):
        raise KeystoneError(f"the workbook came out with the sheets {', '.join(book.sheet_names)}")
    for name, rows in expected.items():
        found = book.get_sheet_by_name(name).to_python(skip_empty_area=False)
        for at, wanted in enumerate(rows):
            there = found[at] if at < len(found) else []
            for n, value in enumerate(wanted):
                got = there[n] if n < len(there) else ""
                if not _same(value, got):
                    raise KeystoneError(f"sheet '{name}', {xl_rowcol_to_cell(at, n)}: {got!r} came out for {value!r}")


def _midnight(day: date) -> datetime:
    return day if isinstance(day, datetime) else datetime(day.year, day.month, day.day)


def _same(wanted: object, got: object) -> bool:
    if wanted is None or wanted == "":
        return got == ""
    if is_number(wanted):
        return is_number(got) and math.isclose(wanted, got, rel_tol=1e-12, abs_tol=1e-12)
    if isinstance(wanted, date):
        return isinstance(got, date) and abs((_midnight(wanted) - _midnight(got)).total_seconds()) < 1
    return bool(wanted == got)
