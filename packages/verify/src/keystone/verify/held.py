"""What a text's numbers are held against: the figures of the run's results by value and unit, and the names those
results use that have a number in them ("0-30 days", "Lake 7"). Built once for a submission and asked for each text."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Collection, Iterator
from datetime import date
from functools import cached_property
from typing import Any, NamedTuple

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.pack import FigureRules
from keystone.core.periods import day_of
from keystone.core.references import Token, ref_to, strings, unit_of
from keystone.core.results import Result, Results
from keystone.core.units import currencies, is_number, split
from keystone.verify.numbers import TypedFigure, days_pattern, given_numbers, mask, typed_figures

LONGEST_NAME = 80
SMALL = 12
"""Up to here a bare number equals some held figure by chance: "two weeks later", "the four of them"."""
_TOKEN = re.compile(r"[^\W_]+")
_CLAUSE_END = re.compile(r"[.!?;:](?=\s|$)|\n")
ISO_DAY = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
PLAIN = ("count", "number", "ratio")


class HeldFigure(NamedTuple):
    ref: str
    value: float
    unit: str | None
    field: str


class HeldList(NamedTuple):
    ref: str
    rows: int
    complete: bool
    name: str


def _word(token: str) -> str:
    """A word as names are compared by: "days" and "day" are one."""
    token = token.lower()
    return token[:-1] if len(token) > 3 and token.endswith("s") and token.isalpha() else token


def _walk(node: Any, path: list[Token]) -> Iterator[tuple[list[Token], Any]]:
    yield path, node
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk(value, [*path, key])
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _walk(value, [*path, i])


def _argument_numbers(args: dict[str, Any], display: Display) -> set[float]:
    found: set[float] = set()
    days: list[date] = []
    for _, node in _walk(args, []):
        if isinstance(node, str):
            found |= given_numbers(mask(node, days_pattern(display)), display)
            days += [d for text in ISO_DAY.findall(node) if (d := day_of(text)) is not None]
        elif is_number(node):
            found.add(float(node))
    if len(days) > 1:  # a window is as long as its days, whether its last one is counted or not
        long = (max(days) - min(days)).days
        found |= {float(long), float(long + 1)}
    return found


def counts_cited(refs: Collection[str], results: int) -> set[int]:
    """How many results a submission cites, and how many rows of each list."""
    rows: dict[str, set[str]] = defaultdict(set)
    for ref in refs:
        for m in re.finditer(r"\[(\d+)\]", ref):
            rows[ref[:m.start()]].add(m.group(1))
    return {results, *map(len, rows.values())} - {0}


def _is_about(field: str, typed: TypedFigure, text: str) -> bool:
    """Whether the words around a typed number name the field: "sold nine" beside `sold`."""
    before, after = _CLAUSE_END.split(text[:typed.start])[-1], _CLAUSE_END.split(text[typed.end:], maxsplit=1)[0]
    there = {_word(w) for w in _TOKEN.findall(f"{before} {after}")}
    return any(_word(w) in there for w in _TOKEN.findall(field) if len(w) > 2)


def is_named_after(figure: HeldFigure, typed: TypedFigure) -> bool:
    """Whether a figure held without a unit is called what a typed one is measured in: "61,877 loans" for `loans`."""
    return typed.kind == "quantity" and split(figure.unit)[0] in (None, *PLAIN) and \
        _word(figure.field) == _word(typed.detail or "")


class Held:
    """The results a submission may use: what it cites first, then everything else the run holds."""

    def __init__(self, results: Results, cited: Collection[Result] = (), *, rules: FigureRules | None = None,
                 display: Display = DEFAULT_DISPLAY, said: Collection[float] = (),
                 counts: Collection[int] = ()) -> None:
        self.results = results
        self.cited = list(cited)
        self.rules = rules or FigureRules()
        self.display = display
        self.said = frozenset(said)
        """Numbers the agent was given: theirs who asked, to be repeated."""
        self.counts = frozenset(counts)
        """How many rows or results the submission cites: "the two stores" beside two rows."""

    @cached_property
    def every(self) -> list[Result]:
        """Every result the submission can see."""
        return self.results.all()

    @cached_property
    def texts(self) -> set[str]:
        """What the results say in words, one value each."""
        return {text.strip().casefold() for r in self.every for text in strings(r.value)}

    @cached_property
    def _others(self) -> list[Result]:
        cited = {r.id for r in self.cited}
        return [r for r in self.every if r.id not in cited]

    @cached_property
    def quantities(self) -> dict[str, str]:
        """How each unit of measure in use is written, and which one it is."""
        details = {d for r in self.every for u in r.units.values() for k, d in [split(u)] if k == "quantity" and d}
        return {**{d: d for d in details},
                **{w: d for d in details if (w := self.display.quantity_words.get(d))}}

    @cached_property
    def _names(self) -> tuple[dict[str, set[tuple[str, ...]]], set[tuple[float, str | None]]]:
        """The names with a number in them, by their first word; and the numbers they state with a unit. A page or
        document gives no names: its numbers are quoted with their source, or not at all."""
        names: set[str] = set()
        for result in self.every:
            if result.outside:
                continue
            for _, node in _walk(result.value, []):
                for text in [node] if isinstance(node, str) else node if isinstance(node, dict) else ():
                    if len(text := str(text)) <= LONGEST_NAME and any(c.isdigit() for c in text):
                        names.add(text)
        starts: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        stated: set[tuple[float, str | None]] = set()
        for name in names:
            words = tuple(map(_word, _TOKEN.findall(name)))
            if re.fullmatch(r"\s*-?[\d.,]*[.,]\d+\s*", name) or not words:
                continue  # "12.5" as text is a figure; whole digits are a code
            starts[words[0]].add(words)
            stated |= {(t.value, t.kind) for t in typed_figures(name, quantities=self.quantities, display=self.display)
                       if t.value is not None and t.kind}
        return starts, stated

    def names_in(self, text: str) -> list[tuple[int, int]]:
        """Where a text writes a name the data holds, whatever stands between its parts ("0–30-day" is "0-30 days")."""
        starts, _ = self._names
        words = list(_TOKEN.finditer(text))
        plain = [_word(w.group(0)) for w in words]
        found = []
        for i, first in enumerate(plain):
            for name in starts.get(first, ()):
                if tuple(plain[i:i + len(name)]) == name:
                    a, b = words[i].start(), words[i + len(name) - 1].end()
                    if not re.search(r"\d[.,]$", text[:a]) and not re.match(r"[.,]\d", text[b:]):
                        found.append((a, b))
        return found

    def typed(self, text: str) -> list[TypedFigure]:
        """The figures typed in a text that are no name's, nor the person's own."""
        found = typed_figures(text, self.rules, quantities=self.quantities, display=self.display,
                              names=self.names_in(text))
        return [t for t in found if any(c.isdigit() for c in t.text) or not self._in_a_name(t, text)]

    @cached_property
    def _phrases(self) -> set[str]:
        """What the project's own data says in a few words."""
        return {said for r in self.every if not r.outside for text in strings(r.value)
                if len(said := text.strip()) <= LONGEST_NAME and " " in said}

    def _in_a_name(self, typed: TypedFigure, text: str) -> bool:
        """Whether a number in words is part of a name the data holds: "Swan Lake for Four"."""
        word = typed.text.casefold()
        return any(at.start() <= typed.start and typed.end <= at.end()
                   for phrase in self._phrases if word in phrase.casefold() and word != phrase.casefold()
                   for at in re.finditer(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE))

    @cached_property
    def _asked_with(self) -> set[float]:
        """The numbers the data was asked for with: a limit, a threshold, the days of a window."""
        return {n for r in self.every if r.kind in ("tool", "query") for n in _argument_numbers(r.args, self.display)}

    def is_given(self, typed: TypedFigure) -> bool:
        """Whether a number is no finding: whoever asked wrote it, the data was asked for with it, or it says in words
        how many of the things cited there are."""
        return typed.value in self.said or typed.value in self._asked_with or \
            (typed.kind is None and typed.text.isalpha() and typed.value in self.counts)

    def is_stated(self, typed: TypedFigure) -> bool:
        """Whether a name states this figure with its unit: "within 90 days" beside the band "61-90 days"."""
        return typed.kind is not None and (typed.value, typed.kind) in self._names[1]

    @cached_property
    def _figures(self) -> tuple[list[HeldFigure], list[HeldFigure]]:
        first, rest = ([HeldFigure(ref_to(r.id, path), float(node), unit_of(r, path),
                                   str(next((k for k in reversed(path) if isinstance(k, str)), "")))
                        for r in part for path, node in _walk(r.value, [])
                        if is_number(node)]
                       for part in (self.cited, self._others))
        return first, rest

    @property
    def of_calculations(self) -> list[HeldFigure]:
        """The figures that were calculated."""
        made = {r.id for r in self.every if r.kind == "calculation"}
        return [f for part in self._figures for f in part if f.ref.partition(".")[0] in made]

    def equal(self, typed: TypedFigure) -> list[HeldFigure]:
        """The held figures a typed number may be: equal at the precision it is written with, in a unit it may have. A
        number in words is no share: "five of them" is not 5.1%."""
        if typed.value is None:
            return []
        value, room = typed.value, typed.step / 2
        for part in self._figures:
            found = [f for f in part if math.isclose(f.value, value, rel_tol=1e-9, abs_tol=room)
                     and (self._may_be(typed, f.unit) or is_named_after(f, typed))]
            if found:
                return found
        return []

    def _may_be(self, typed: TypedFigure, unit: str | None) -> bool:
        kind, detail = split(unit)
        if typed.kind == "money":
            own, named = self.display.currency, typed.detail or ""
            meant = (own.code,) if own.uses(named) else currencies(named)
            return kind == "money" and (detail or own.code) in meant
        if typed.kind == "quantity":
            return kind == "quantity" and detail == self.quantities.get(typed.detail or "", typed.detail)
        if typed.kind == "percent":
            return kind in ("percent", "points")
        if typed.kind == "days":
            return kind == "days"
        if typed.kind == "scaled":
            return kind not in ("percent", "points", "days")
        return kind not in ("percent", "points") or not typed.text.isalpha()

    def certain(self, typed: TypedFigure, equal: list[HeldFigure], text: str) -> str | None:
        """The reference of the one figure a typed number is, when code can tell. A bare number is never one with a
        unit: linked, it would say a unit nobody wrote. A small one must stand with a word of what it counts."""
        if typed.kind is None:
            equal = [f for f in equal if (split(f.unit)[0] in PLAIN or f.unit == "quantity")
                     and (abs(f.value) > SMALL or _is_about(f.field, typed, text))]
        return equal[0].ref if equal and len({(f.field, f.value, f.unit) for f in equal}) == 1 else None

    @cached_property
    def _lists(self) -> tuple[list[HeldList], list[HeldList]]:
        """The lists of the cited results and of the others, with their size. How many hits a search gave counts
        nothing."""
        cited, others = ([HeldList(ref_to(r.id, path), len(node), info is None or info.complete,
                                    str(path[-1]) if path else "")
                          for r in part if not r.outside for path, node in _walk(r.value, [])
                          if isinstance(node, list) and not any(isinstance(k, int) for k in path)
                          for info in [r.lists.get(".".join(map(str, path)))]]
                         for part in (self.cited, self._others))
        return cited, others

    def counted(self, typed: TypedFigure, text: str) -> HeldList | None:
        """The list whose rows a bare number counts, a whole one first: a cited one, or one that is called what the
        number stands beside ("13 performances" for `performances`)."""
        if typed.kind is not None or typed.step != 1:
            return None
        cited, others = self._lists
        same = [x for x in cited if x.rows == typed.value]
        named = [x for x in others if x.rows == typed.value and x.complete and _is_about(x.name, typed, text)]
        return next((x for x in (*same, *named) if x.complete), same[0] if same else None)

    def counts_few(self, typed: TypedFigure, text: str) -> bool:
        """Whether a small number is the size of a whole list. It may equal a figure in it by chance: "all 4 titles"
        beside a title that 4 readers wait for."""
        counted = self.counted(typed, text) if typed.value is not None and typed.value <= SMALL else None
        return counted is not None and counted.complete
