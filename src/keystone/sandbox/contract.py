"""What a data task must hand back, and what code says about the work behind it (G9). The model that wrote the code
never decides whether its result is verified."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, ValidationError, model_validator

from keystone.core.units import TIME_KINDS, is_number, kind_of
from keystone.sandbox.session import Input

NOTES, FILTERS, CLEANING = "notes", "filters", "cleaning"
WORKING = (NOTES, FILTERS, CLEANING)
"""Parts any answer may have beside those asked for: how it was made."""


class Filter(BaseModel):
    """A step that kept some rows and left out the rest."""

    step: str
    rows_in: int = Field(ge=0)
    rows_out: int = Field(ge=0)

    @model_validator(mode="after")
    def _fewer(self) -> Filter:
        if self.rows_out > self.rows_in:
            raise ValueError(f"{self.rows_out:,} rows can't be kept of {self.rows_in:,}")
        return self


class Mended(BaseModel):
    """A step that put values right."""

    step: str
    rows_affected: int = Field(ge=0)


class Working(BaseModel):
    """How an answer was made, as its code recorded it."""

    notes: list[str] = Field(default_factory=list)
    filters: list[Filter] = Field(default_factory=list)
    cleaning: list[Mended] = Field(default_factory=list)

    @classmethod
    def split(cls, handed_in: dict[str, Any]) -> tuple[dict[str, Any], Working, list[str]]:
        """The answer without its working, the working, and what is wrong with that."""
        answer = {name: value for name, value in handed_in.items() if name not in WORKING}
        given = {name: handed_in[name] for name in WORKING if handed_in.get(name)}
        if isinstance(given.get(NOTES), str):
            given[NOTES] = [given[NOTES]]
        try:
            return answer, cls.model_validate(given), []
        except ValidationError as exc:
            return answer, cls(), [f"'{'.'.join(map(str, e['loc']))}': {e['msg']}" for e in exc.errors()]

    def lines(self) -> list[str]:
        """What it says to a reader, without the steps that changed nothing."""
        kept = [f"{f.step}: {f.rows_out:,} of {f.rows_in:,} rows kept" for f in self.filters if f.rows_out < f.rows_in]
        mended = [f"{c.step}: {c.rows_affected:,} rows put right" for c in self.cleaning if c.rows_affected]
        return [*kept, *mended, *self.notes]


class Contract(BaseModel):
    """The shape of the answer: figures by name with their unit, and the columns of a table called `rows`."""

    figures: dict[str, str] = Field(default_factory=dict)
    rows: dict[str, str] = Field(default_factory=dict)

    def problems(self, answer: dict[str, Any], max_rows: int) -> list[str]:
        """Everything about `answer` that isn't as asked."""
        wanted = [*self.figures, *(["rows"] if self.rows else [])]
        found = [f"'{name}' is missing" for name in wanted if name not in answer]
        found += [f"'{name}' was not asked for" for name in answer if name not in wanted]
        found += [f"'{name}': {why}" for name, unit in self.figures.items()
                  if name in answer and (why := _wrong(answer[name], unit))]
        rows = answer.get("rows") if self.rows else None
        return found + (_wrong_rows(rows, self.rows, max_rows) if self.rows and "rows" in answer else [])

    def tidy(self, answer: dict[str, Any]) -> dict[str, Any]:
        """An answer without problems, its dates as days: pandas gives every date a time."""
        done = {name: _day(value, self.figures.get(name, "")) for name, value in answer.items()}
        if self.rows:
            done["rows"] = [{c: _day(v, self.rows[c]) for c, v in row.items()} for row in answer["rows"]]
        return done


def _is_date(value: Any) -> bool:
    try:
        datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


def _day(value: Any, unit: str) -> Any:
    return value[:10] if kind_of(unit) == "date" and isinstance(value, str) else value


def _wrong(value: Any, unit: str) -> str | None:
    if value is None:
        return "it is empty (None or NaN); if there is no such figure, say so in an error"
    if kind_of(unit) in TIME_KINDS:
        return None if _is_date(value) else f"a {unit} must be written YYYY-MM-DD"
    if kind_of(unit) == "text":
        return None if isinstance(value, str) else f"a text is needed, not {type(value).__name__}"
    return None if is_number(value) else f"a {unit} must be one number, not {type(value).__name__}"


def _wrong_rows(rows: Any, columns: dict[str, str], max_rows: int) -> list[str]:
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return ["'rows' must be a DataFrame or a list of dicts"]
    if len(rows) > max_rows:
        return [f"'rows' has {len(rows):,} rows and may have {max_rows:,}"]
    present = {c for r in rows for c in r}
    found = [f"'rows' has no column '{c}'" for c in columns if rows and c not in present]
    found += [f"'rows' has a column '{c}' that was not asked for" for c in sorted(present - set(columns))]
    for column, unit in columns.items():
        wrong = next((why for r in rows if r.get(column) is not None and (why := _wrong(r[column], unit))), None)
        if wrong:
            found.append(f"'rows', column '{column}': {wrong}")
    return found


def looks_empty(answer: dict[str, Any]) -> bool:
    """No rows, or nothing but zeros: now and then right, and what a plan that failed looks like."""
    values = [v for k, v in answer.items() if k != "rows"]
    return answer.get("rows") == [] or (bool(values) and not answer.get("rows") and not any(values))


def doubts(answer: dict[str, Any], used: dict[str, Input], typed: list[str]) -> tuple[list[str], list[str]]:
    """Why the result can't be called verified: what the code could do better, and what only the data could. `typed`
    are the numbers in the code that have no source."""
    own, data = [], []
    if typed:
        own.append(f"the code uses figures that no source gives: {', '.join(typed)}")
    if not used:
        own.append("the code read none of its inputs")
    rows, read = len(answer.get("rows") or []), sum(len(i.rows) for i in used.values())
    if rows > read:
        own.append(f"it returns {rows:,} rows and read {read:,}: a join may have repeated some")
    data += [f"the list from {given.source} is cut: totals and rankings cover only the {len(given.rows):,} rows held"
             for given in used.values() if not given.complete]
    data += [f"the result of {given.source} it used was itself not verified" for given in used.values()
             if given.doubted]
    return own, data
