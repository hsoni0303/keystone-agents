"""One value of a request, read by its field's rules, whether it is copied from data or written by a person."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from keystone.core.display import DEFAULT_DISPLAY, Display, as_moment, as_number, figure
from keystone.core.requests.kinds import RequestField, RequestKind
from keystone.core.requests.record import Line, RequestError, Value
from keystone.core.units import TIME_KINDS, addable, is_number, kind_of


@dataclass(frozen=True)
class Reading:
    """How values read here: the display rules, and the master lists codes are named by."""

    display: Display = field(default_factory=lambda: DEFAULT_DISPLAY)
    masters: Mapping[str, Mapping[str, str]] = field(default_factory=dict)

    def value(self, name: str, rules: RequestField, raw: Any, *, unit: str | None = None, ref: str | None = None
              ) -> Value:
        raw = raw.strip() if isinstance(raw, str) else raw
        if raw is None or raw == "":
            if rules.required:
                raise RequestError(f"{name} is empty")
            return Value(shown="", ref=ref)
        if isinstance(raw, dict | list):
            raise RequestError(f"{name} takes one value, not a list or a group")
        if rules.type == "number":
            return self._figure(name, rules, raw, unit, ref)
        if rules.type == "date":
            if (day := as_moment(raw)) is None:
                raise RequestError(f"{name} is a date, and '{raw}' is none", fix="write it as 2027-01-31")
            kind = unit if kind_of(unit) in TIME_KINDS else "date"
            return Value(value=day.isoformat(), unit=kind, shown=figure(day.isoformat(), kind, self.display), ref=ref)
        return self._text(name, rules, raw, unit, ref)

    def _figure(self, name: str, rules: RequestField, raw: Any, unit: str | None, ref: str | None) -> Value:
        if isinstance(raw, str):
            raw = written if (written := as_number(raw, self.display)) is not None else raw
        if not is_number(raw):
            raise RequestError(f"{name} is a figure, and '{raw}' is none")
        raw = int(raw) if isinstance(raw, float) and raw.is_integer() else raw
        if rules.unit and unit and "number" not in (kind_of(unit), kind_of(rules.unit)) \
                and kind_of(unit) != kind_of(rules.unit):
            raise RequestError(f"{name} is in {rules.unit}, and this is in {unit}")
        unit = unit or rules.unit
        shown = figure(raw, unit, self.display)
        if rules.above is not None and raw <= rules.above:
            raise RequestError(f"{name} must be above {rules.above:g}, and this is {shown}")
        if rules.at_most is not None and raw > rules.at_most:
            raise RequestError(f"{name} can be {rules.at_most:g} at most, and this is {shown}")
        return Value(value=raw, unit=unit, shown=shown, ref=ref)

    def _text(self, name: str, rules: RequestField, raw: Any, unit: str | None, ref: str | None) -> Value:
        text = str(int(raw)) if isinstance(raw, float) and raw.is_integer() else str(raw)
        if rules.names:
            codes = self.masters.get(rules.names, {})
            code = text if text in codes else None
            if code is None:
                fits = [c for c, label in codes.items() if label.casefold() == text.casefold()]
                if len(fits) != 1:
                    raise RequestError(f"{name}: '{text}' is " + ("the name of several" if fits else "no name or code")
                                       + f" in the list '{rules.names}'")
                code = fits[0]
            return Value(value=code, shown=f"{codes[code]} ({code})" if codes[code] != code else code, ref=ref)
        if rules.choices:
            choice = next((c for c in rules.choices if c.casefold() == text.casefold()), None)
            if choice is None:
                raise RequestError(f"{name} is one of: {', '.join(rules.choices)}; not '{text}'")
            text = choice
        shown = figure(raw, unit, self.display) if unit and kind_of(unit) != "text" else text
        return Value(value=text, shown=shown, ref=ref)

    def totals(self, kind: RequestKind, lines: Iterable[Line]) -> dict[str, Value]:
        """The sum of each field that has one, over the lines that count. Figures in different units have none."""
        held = list(lines)
        found = {}
        for name, rules in kind.lines.items():
            values = [v for line in held if (v := line.values.get(name)) is not None and v.value is not None]
            if not rules.total or not values or not all(addable(values[0].unit, v.unit) for v in values):
                continue
            total, unit = sum(v.value for v in values), values[0].unit
            total = round(total, 10) if isinstance(total, float) else total
            found[name] = Value(value=total, unit=unit, shown=figure(total, unit, self.display))
        return found
