"""Code renders the accepted answer (G1): references become formatted figures, tables are filled from held rows, and
the time the data is from is stated (G10)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from keystone.core.display import AS_OF, COVERS, DEFAULT_DISPLAY, NOT_CHECKED, Display, figure, moment
from keystone.core.pack import Labels
from keystone.core.periods import BETWEEN, covered, in_words
from keystone.core.references import BRACED, REFERENCE, bare, braced, cited_results, resolve, unit_of
from keystone.core.render import in_cell, render
from keystone.core.results import Results
from keystone.core.units import TIME_KINDS, is_number, kind_of
from keystone.core.words import phrase
from keystone.verify.schemas import Answer, Figure, Report, TableRef, column_keys, references_in

M = TypeVar("M", bound=BaseModel)
TABLE_ROWS = 50
"""Rows of a list that an answer shows; the text says how many there are."""
ROWS_SHOWN, NOT_A_TABLE = phrase("{shown} of {total} rows shown."), phrase("[not a table: {}]")
DETAILS = phrase("Details")
PARTS = {"caveats": phrase("Caveats"), "next_steps": phrase("Next steps"), "not_covered": phrase("Not covered"),
         "scope": phrase("Scope"), "assumptions": phrase("Assumptions"), "not_mine": phrase("For another member"),
         "open_questions": phrase("Open questions")}
"""What stands over the parts of an answer or report."""


@dataclass
class RenderedAnswer:
    text: str
    data: dict[str, Any]
    figures: dict[str, str] = field(default_factory=dict)
    data_as_of: str | None = None
    covers: dict[str, list[str]] = field(default_factory=dict)


def qualify_data(data: Any, prefix: str) -> Any:
    """Plain answer or report data with every reference prefixed: a worker's `{p1.total}` seen from its parent is
    `{sales1.p1.total}`."""
    if not prefix:
        return data
    if isinstance(data, str):
        return REFERENCE.sub(lambda m: "{" + prefix + "." + m.group(1) + "}", data)
    if isinstance(data, list):
        return [qualify_data(item, prefix) for item in data]
    return {k: qualify_data(v, prefix) for k, v in data.items()} if isinstance(data, dict) else data


def qualify(obj: M, prefix: str) -> M:
    """The same answer or report with every reference prefixed (see `qualify_data`)."""
    return type(obj).model_validate(qualify_data(obj.model_dump(), prefix)) if prefix else obj


def written(rows: list[list[str]]) -> str:
    """A table as it was written, its short rows filled up."""
    wide = max((len(r) for r in rows), default=0)
    if len(rows) < 2 or not wide:
        return ""
    lines = ["| " + " | ".join(in_cell(c) for c in [*r, *[""] * (wide - len(r))]) + " |" for r in rows]
    return "\n".join([lines[0], "|" + "---|" * wide, *lines[1:]])


def table_markdown(table: TableRef, results: Results, display: Display, labels: Labels | None = None,
                   here: bool = False) -> tuple[str, list[dict[str, Any]]]:
    """A held list as a table, with the pack's headings and names for codes, and its rows as shown. `here`: it stands
    among the words."""
    found = resolve(table.ref, results)
    if found is None or not isinstance(found.value, list):
        return display.say(NOT_A_TABLE, table.ref), []
    rows = [r for r in found.value if isinstance(r, dict)][:TABLE_ROWS]
    columns = table.columns or list(dict.fromkeys(k for r in rows for k in r))
    keys, _ = column_keys(columns, rows)
    known = {col: label for col in columns if (label := (labels or Labels()).columns.get(keys.get(col, col)))}
    shown: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        cells = {}
        for col in columns:
            key = keys.get(col, col)
            value, unit = row.get(key), unit_of(found.result, [*found.path, i, key])
            if value is None or isinstance(value, bool) or is_number(value) or kind_of(unit) in TIME_KINDS:
                cells[col] = figure(value, unit, display)
            else:
                cells[col] = known[col].values.get(str(value), str(value)) if col in known else str(value)
        shown.append(cells)
    title = render(table.title, results, display).text.strip("*_ ") if table.title else ""
    if not here:
        title = title or display.say(DETAILS)
    mark = "**" if here else "*"  # a client with room beside the chat puts those in italics there
    head = f"{mark}{title}{mark}\n\n" if title else ""
    heads = [(known[c].label if c in known else None) or c for c in columns]
    lines = ["| " + " | ".join(heads) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(in_cell(r[c]) for c in columns) + " |" for r in shown]
    total = len(found.value)
    more = f"\n\n_{display.say(ROWS_SHOWN, shown=len(rows), total=total)}_" if total > len(rows) else ""
    return head + "\n".join(lines) + more, shown


def data_as_of(obj: BaseModel, results: Results, display: Display) -> str | None:
    """When the figures were measured: a moment, or the first and the last day where they are of several, for the oldest
    alone would make all of them look old."""
    stamps = [r.measured_at for r in cited_results(references_in(obj), results) if r.measured_at]
    if not stamps:
        return None
    first, last = min(stamps), max(stamps)
    days = [moment(_local(at, display).date(), "date", display) for at in (first, last)]
    if days[0] != days[1]:
        return display.say(BETWEEN, *days)
    return days[0] if _local(first, display).time() == time() else moment(first, "datetime", display)


def _local(at: datetime, display: Display) -> datetime:
    return at.astimezone(ZoneInfo(display.timezone)) if at.tzinfo is not None else at


def not_checked(doubts: Sequence[str], display: Display) -> str:
    return f"_{display.say(NOT_CHECKED)}: {'; '.join(doubts)}._"


def _bullets(title: str, items: list[str]) -> str:
    return f"**{title}**\n" + "\n".join(f"- {i}" for i in items) if items else ""


def render_object(obj: BaseModel, results: Results, display: Display = DEFAULT_DISPLAY,
                  doubts: Sequence[str] = (), labels: Labels | None = None) -> RenderedAnswer:
    """Render an answer or report to markdown and to data with figures filled in. `doubts`: what a reader is told of
    it (`keystone.verify.doubts`)."""
    figures: dict[str, str] = {}

    def text(value: str) -> str:
        done = render(value, results, display)
        figures.update(done.figures)
        return done.text

    def tables(refs: list[TableRef]) -> list[dict[str, Any]]:
        shown = []
        for ref in refs:
            here = ref.in_chat or len(refs) == 1
            markdown, rows = table_markdown(ref, results, display, labels, here)
            parts.append(markdown)
            shown.append({"title": ref.title, "rows": rows, "in_chat": here})
        return shown

    parts: list[str] = []
    data: dict[str, Any] = {}
    if isinstance(obj, Answer):
        data = _answer(obj, tables, text, parts, display)
    elif isinstance(obj, Report):
        data = _report(obj, tables, text, parts, display)
    else:
        data = {k: text(v) if isinstance(v, str) else v for k, v in obj.model_dump().items()}
        parts.extend(f"**{k}**: {v}" for k, v in data.items() if isinstance(v, str))
    covers = covered(references_in(obj), results)
    if (period := in_words(covers)) is not None:
        parts.append(f"_{display.say(COVERS, period)}_")
    stamp = data_as_of(obj, results, display)
    if stamp:
        parts.append(f"_{display.say(AS_OF, stamp)}_")
    if doubts:
        parts.append(not_checked(doubts, display))
    body = "\n\n".join(p for p in parts if p)
    return RenderedAnswer(text=re.sub(r"\n{3,}", "\n\n", body), data=data, figures=figures, data_as_of=stamp,
                          covers=covers)


def _figures(figs: list[Figure], above: Iterable[str], text: Any, parts: list[str]) -> list[str]:
    """Each figure with its label. Written are those that don't stand in the text above already."""
    said = {bare(ref) for part in above for ref in BRACED.findall(part)}
    lines = [f"{text(f.label)}: {text(braced(f.ref))}" for f in figs]
    parts.append("\n".join(f"- {line}" for f, line in zip(figs, lines, strict=True) if bare(f.ref) not in said))
    return lines


def _answer(obj: Answer, tables: Any, text: Any, parts: list[str], display: Display) -> dict[str, Any]:
    data: dict[str, Any] = {"summary": text(obj.summary)}
    first, _, rest = data["summary"].partition("\n\n")
    data["compared"] = [[text(cell) for cell in row] for row in obj.compared]
    parts += [first, written(data["compared"]), rest]
    if obj.key_figures:
        data["key_figures"] = _figures(obj.key_figures, [obj.summary], text, parts)
    data["points"] = [text(p) for p in obj.points]
    parts.append("\n".join(f"- {p}" for p in data["points"]))
    data["sections"] = [{"heading": text(s.heading), "text": text(s.text)} for s in obj.sections]
    parts.extend(f"### {s['heading']}\n\n{s['text']}" for s in data["sections"])
    data["tables"] = tables(obj.tables)
    for name in ("caveats", "next_steps", "not_covered", "scope"):
        data[name] = [text(c) for c in getattr(obj, name)]
        parts.append(_bullets(display.say(PARTS[name]), data[name]))
    return data


def _report(obj: Report, tables: Any, text: Any, parts: list[str], display: Display) -> dict[str, Any]:
    data: dict[str, Any] = {"findings": [text(f) for f in obj.findings]}
    parts.append("\n".join(f"- {f}" for f in data["findings"]))
    _figures(obj.figures, obj.findings, text, parts)
    data["tables"] = tables(obj.tables)
    for name in ("caveats", "assumptions", "not_mine"):
        data[name] = [text(c) for c in getattr(obj, name)]
        parts.append(_bullets(display.say(PARTS[name]), data[name]))
    data["open_questions"] = [{"question": text(q.question), "options": [text(o) for o in q.options]}
                              for q in obj.open_questions]
    parts.append(_bullets(display.say(PARTS["open_questions"]), [q["question"] for q in data["open_questions"]]))
    return data
