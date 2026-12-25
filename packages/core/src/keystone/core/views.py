"""What the model sees of a held result (G1, G2): every figure as the reference to write and how it will read, lists
as tables with one citation template, and large lists as their shape plus a handle instead of their rows."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from keystone.core.display import DEFAULT_DISPLAY, Display, figure
from keystone.core.references import Token, path_text, ref_to, unit_of
from keystone.core.results import Result
from keystone.core.units import TIME_KINDS, is_number, kind_of

DataToModel = Literal["summary", "rows"]
ROW = "#"
SMALL_ROWS = 25
"""A list of up to so many rows is shown whole, unless the project says otherwise (`context.small_list_rows`)."""
TOLD_VALUES = 12
"""Different texts of a column that the model is told of a list it isn't shown."""
HIDDEN_ROWS_NOTE = ("{n} rows are held, not shown. Use query/lookup with this result's id to filter, group or rank "
                    "them; cite rows only from a result you can see.")


def shortened(text: str, most: int) -> str:
    """A text, or its first `most` characters and a mark that more follows."""
    return text if len(text) <= most else text[:most] + " …"


def _is_table(rows: list[Any]) -> bool:
    return bool(rows) and all(isinstance(r, dict) and r for r in rows) and all(
        not isinstance(v, dict | list) for r in rows for v in r.values())


def profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """A list's shape for the model: its columns and, per column, what kind of values it holds."""
    columns: dict[str, dict[str, Any]] = {}
    for row in rows:
        for key, value in row.items():
            col = columns.setdefault(key, {"numbers": 0, "texts": 0, "empty": 0, "distinct": set()})
            if value is None:
                col["empty"] += 1
            elif is_number(value):
                col["numbers"] += 1
            else:
                col["texts"] += 1
                if len(col["distinct"]) <= TOLD_VALUES:
                    col["distinct"].add(str(value))
    out = {}
    for key, col in columns.items():
        kind = "number" if col["numbers"] >= col["texts"] else "text"
        entry: dict[str, Any] = {"kind": kind}
        if col["empty"]:
            entry["empty"] = col["empty"]
        if kind == "text":
            values = sorted(col["distinct"])
            entry["values" if len(values) <= TOLD_VALUES else "examples"] = values[:TOLD_VALUES]
        out[key] = entry
    return out


@dataclass(frozen=True)
class _Viewer:
    result: Result
    display: Display
    mode: DataToModel
    small: int

    def leaf(self, path: list[Token], value: Any) -> Any:
        unit = unit_of(self.result, path)
        if isinstance(value, bool) or value is None:
            return value
        if is_number(value) or (isinstance(value, str) and kind_of(unit) in TIME_KINDS):
            return {"cite": f"{{{ref_to(self.result.id, path)}}}", "reads": figure(value, unit, self.display)}
        return value

    def table(self, path: list[Token], rows: list[dict[str, Any]]) -> dict[str, Any]:
        info = self.result.lists.get(path_text(path))
        head: dict[str, Any] = {"cite": f"{{{ref_to(self.result.id, path)}[{ROW}].<column>}}", "returned": len(rows)}
        if info is not None:
            head["total"] = info.total
            head["complete"] = info.complete
        if self.mode == "summary" and len(rows) > self.small:
            head["columns"] = profile(rows)
            head["note"] = HIDDEN_ROWS_NOTE.format(n=len(rows))
            return {"table": head}
        columns = list(dict.fromkeys(c for r in rows for c in r))

        def cell(row: dict[str, Any], i: int, column: str) -> Any:
            shown = self.leaf([*path, i, column], row.get(column))
            return shown["reads"] if isinstance(shown, dict) else shown

        head["columns"] = [ROW, *columns]
        head["rows"] = [[i, *(cell(r, i, c) for c in columns)] for i, r in enumerate(rows)]
        return {"table": head}

    def walk(self, node: Any, path: list[Token]) -> Any:
        if isinstance(node, dict):
            return {k: self.walk(v, [*path, k]) for k, v in node.items()}
        if isinstance(node, list):
            if _is_table(node):
                return self.table(path, node)
            if self.mode == "summary" and len(node) > self.small:
                return {"list": {"returned": len(node), "first": node[: self.small],
                                 "note": "more items are held, not shown"}}
            return [self.walk(v, [*path, i]) for i, v in enumerate(node)]
        return self.leaf(path, node)


def model_view(result: Result, display: Display = DEFAULT_DISPLAY, *, mode: DataToModel = "summary",
               small: int = SMALL_ROWS) -> dict[str, Any]:
    """The view of `result` the model reads: its id, what it holds with citations, and its caveats."""
    viewer = _Viewer(result=result, display=display, mode=mode, small=small)
    view: dict[str, Any] = {"result": result.id, "holds": viewer.walk(result.value, [])}
    if result.verified is not None:
        view["verified"] = result.verified
    if result.meanings:
        view["meanings"] = result.meanings
    if result.periods:
        view["covers"] = result.periods
    if result.caveats:
        view["caveats"] = result.caveats
    if result.fresh_at:
        view["data_as_of"] = figure(result.fresh_at.isoformat(), "datetime", display)
    return view


def as_text(view: dict[str, Any]) -> str:
    return json.dumps(view, ensure_ascii=False, default=str, separators=(",", ":"))


def text_of(value: Any) -> str:
    """A text as it is, anything else as JSON."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def as_evidence(result: Result) -> str:
    """A held result as a judge of the answer reads it: what was asked for, and all that came back."""
    return f"[{result.id}] {result.source or result.kind} {text_of(result.args)}\n{text_of(result.value)}"
