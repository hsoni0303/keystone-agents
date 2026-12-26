"""How many (G7): sentences about a whole list ("the only two", "none", "7 of the 20", "the rest"), counted by code over
its rows. Every figure in "Harbour and Hill are the only two down more than 10%" can be right and the sentence wrong,
because a third one is too.

Only a sentence that is understood whole is judged. A word that no list explains ("in the north") may leave rows out,
so it leaves the sentence alone, and so does a second reading that says something else. It reads English."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from typing import Any, NamedTuple

from pydantic import BaseModel

from keystone.core.daynames import is_english
from keystone.core.reconcile import equal
from keystone.core.references import BRACED, Resolved, Token, braced, is_whole, ref_to, resolve, unit_of
from keystone.core.results import Result
from keystone.core.units import is_number, split
from keystone.verify.claims import place_of
from keystone.verify.held import LONGEST_NAME, Held, walk
from keystone.verify.names import sentences
from keystone.verify.numbers import TypedFigure, typed_figures
from keystone.verify.protocols import CheckContext, Issue, check
from keystone.verify.schemas import text_parts

SHOWN = 8
"""Rows named to the writer."""
TOTALS = frozenset({"total", "all", "overall", "sum"})
"""What a row is called that is no thing of its own."""
_N = r"#\d+"
_ROWS = rf"§[\d.]+(?:\s*\({_N}\))?"
"""In a sentence as it is read here a number is `#` and its place, and a row's name `§` and its row."""
_SEVERAL = re.compile(rf"{_ROWS}(?:\s*(?:,\s*and\b|,|&|\band\b)\s*{_ROWS})*")
_CLAUSE_END = re.compile(r"[,;:()–—]|\b(?:and|while|whereas|though|although)\b")
_NARROWS = re.compile(
    r"n['’]t\b|\?|\b(?:not\b(?! (?:one|a single)\b)|never|without|except|apart|besides|excluding|other than|but|unless|"
    r"if|when|where|or|nearly|almost|about|roughly|up and running)\b"
    r"|(?:^|[,;:(–—])\s*(?:in|of|for|during|since|over|among|within|on|at|by|from|after|before|this|last|with|as)\b")
"""What makes a sentence say less, or something else, than its other words do; also a part that says where or when."""
_OF = rf"(?:\s+of)?(?:\s+(?:the|its|our|their|these|those))?(?:\s+(?P<all>{_N}))?"
_HOW_MANY = tuple((kind, re.compile(pattern)) for kind, pattern in (
    ("some", rf"(?:only\s+|just\s+|exactly\s+)?(?P<n>{_N})\s+(?:out\s+)?of\s+(?:(?:the|its|our|their|all)\s+)*"
             rf"(?P<all>{_N})"),
    ("only", rf"\b(?:the\s+)?only\s+(?P<n>{_N}|one\b)|\bthe\s+only\b|\bonly(?=\s+§)"),
    ("rest", rf"\b(?:all\s+)?the\s+(?:rest|others?)\b(?:\s+of\s+them)?(?:\s+(?P<all>{_N}))?"),
    ("none", rf"\b(?:none|not\s+(?:one|a\s+single))\b{_OF}|^\s*(?:there\s+(?:is|are)\s+)?no\b"),
    ("most", rf"^\s*(?:most|(?:the|a)\s+majority|more\s+than\s+half)\b{_OF}"),
    ("all", rf"\b(?:all|every(?:\s+one)?|each)\b{_OF}")))
_IS_SO = re.compile(
    r"\b(?:(?P<up>up|rose|risen|gained|grew|grown|increased|climbed|positive|higher(?! than))|(?P<moved>moved|changed)|"
    r"(?P<down>down|fell|fallen|lost|dropped|declined|decreased|shrank|negative|lower(?! than)))\b(?:\s+by\b)?"
    rf"|\b(?:(?P<more>(?:more|greater|higher|larger)\s+than|over|above|exceeding|exceeds?|exceeded)|(?P<least>at\s+least)|"
    rf"(?P<less>(?:less|fewer|lower|smaller)\s+than|under|below)|(?P<most>at\s+most))\s+(?P<limit>{_N})"
    rf"|\bwithin\s+(?P<near>{_N})\s+of\s+(?:zero|flat|unchanged)\b|\b(?P<flat>unchanged|flat)\b")
_MAY_COUNT = re.compile(r"\b(?:only|none|no|not|all|every|each|most|majority|half|rest|others?|of)\b", re.IGNORECASE)


def _stem(word: str) -> str:
    """A word as two of them are compared: "branches" and "branch" are one."""
    word = re.sub(r"ies$", "y", re.sub(r"(?<=ch|sh|ss)es$|(?<=[xz])es$", "", word.lower()))
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[^\W_]+", text)}


_FILLS = _stems("a an are be been had has have in is it its of so still that the their them there these they this "
                "was were which with one row")
_MOVES = _stems("change growth delta diff difference return variance gain trend")
"""What a column is called whose sign says up or down. One with a figure below zero is such a column too."""


class Counted(NamedTuple):
    """What a list says to a part of a sentence."""

    holds: bool
    key: tuple[str, ...]
    """The rows it is true of, by name: two readings that agree on them are one."""
    says: str
    numbers: tuple[str, ...]
    """The numbers of rows that the words type."""


@dataclass(frozen=True)
class _List:
    """A whole held list whose rows each have a name of their own."""

    held: Held
    result: Result
    path: tuple[Token, ...]
    rows: dict[str, tuple[int, dict[str, Any]]]
    """By name, with their place in the list."""
    nouns: frozenset[str]

    @cached_property
    def names(self) -> list[str]:
        return list(self.rows)

    @cached_property
    def _pattern(self) -> re.Pattern[str]:
        known = "|".join(re.escape(name) for name in sorted(self.names, key=len, reverse=True))
        return re.compile(rf"{BRACED.pattern}|(?<!\w)(?P<name>{known})(?!\w)", re.IGNORECASE)

    @cached_property
    def columns(self) -> dict[str, list[float]]:
        """Those with a figure in each row."""
        rows = [row for _, row in self.rows.values()]
        return {column: [row[column] for row in rows] for column in rows[0]
                if all(is_number(row.get(column)) for row in rows)}

    def read(self, sentence: str) -> Iterator[Counted | None]:
        """What the list says to each part of a sentence that counts; None for a part it can't read."""
        at = {name.casefold(): i for i, name in enumerate(self.names)}
        numbers: list[TypedFigure | Resolved] = []

        def cited(match: re.Match[str]) -> str:
            found = resolve(match.group(1), self.held.results)
            if found is None or not is_number(found.value):
                return match.group(0)
            numbers.append(found)
            return f"#{len(numbers) - 1}"

        text = self._pattern.sub(lambda m: f"§{at[m['name'].casefold()]}" if m["name"] else m.group(0), sentence)
        for typed in reversed(typed_figures(text, quantities=self.held.quantities, display=self.held.display)):
            if typed.value is not None and not text[:typed.start].endswith("§"):
                numbers.append(typed)
                text = f"{text[:typed.start]}#{len(numbers) - 1}{text[typed.end:]}"
        text = re.sub(r"[*`]", "", BRACED.sub(cited, text)).lower()
        text = _SEVERAL.sub(lambda m: "§" + ".".join(re.findall(r"§(\d+)", m.group(0))), text)
        narrowed, named = _NARROWS.search(text), _rows_in(text)
        columns = {place[2] for n in numbers if isinstance(n, Resolved) and (place := place_of(n)) is not None}
        for clause in _CLAUSE_END.split(text):
            found = next(((kind, m) for kind, pattern in _HOW_MANY if (m := pattern.search(clause))), None)
            if found is not None:
                yield None if narrowed else self._count(clause, *found, numbers, named, columns)

    def _count(self, clause: str, kind: str, quantity: re.Match[str], numbers: list[TypedFigure | Resolved],
               named: set[int], cited: set[str]) -> Counted | None:
        said = quantity.groupdict()
        rest = f"{clause[:quantity.start()]} {clause[quantity.end():]}"
        so = list(_IS_SO.finditer(rest))
        parts = {name: value for m in so for name, value in m.groupdict().items() if value}
        left = _IS_SO.sub(" ", rest)
        unused = {int(n) for n in re.findall(r"#(\d+)", left)}
        here, whole = _rows_in(clause), _how_many(said.get("all"), numbers)
        if not so or len(so) > 2 or len(parts) != sum(sum(map(bool, m.groups())) for m in so) or \
                any(isinstance(numbers[n], TypedFigure) for n in unused):
            return None
        column = self._column(_stems(re.sub(r"[§#][\d.]+", " ", left)) - _FILLS - self.nouns, parts, numbers, cited)
        count = len(here) or -1 if said.get("n") is None else _how_many(said["n"], numbers)
        if column is None or whole == -1 or (kind in ("only", "some") and count == -1) or \
                (here and kind != "only") or (kind == "rest" and not named):
            return None
        true = {i for i, value in enumerate(self.columns[column]) if _is_so(value, parts, numbers)}
        of = set(range(len(self.names))) - (named if kind == "rest" else set())
        if whole is not None and whole != len(of):
            return None
        holds = {"some": len(true) == count, "only": len(true) == count and here <= true, "none": not true,
                 "most": 2 * len(true) > len(of), "all": of <= true, "rest": of <= true}[kind]
        words = tuple(n.text for ref in (said.get("n"), said.get("all")) if ref and ref != "one"
                      and isinstance(n := numbers[int(ref[1:])], TypedFigure))
        return Counted(holds, tuple(self.names[i] for i in sorted(true)),
                       self._says(clause, numbers, column, true & of, of, kind), words)

    def _column(self, words: set[str], parts: dict[str, str], numbers: list[TypedFigure | Resolved],
                cited: set[str]) -> str | None:
        """The one column the words can be about; None where there is none, or more than one."""
        limit = next((numbers[int(parts[name][1:])] for name in ("limit", "near") if name in parts), None)
        moves = not {"up", "down", "moved", "near", "flat"}.isdisjoint(parts)
        fit = [c for c, values in self.columns.items() if words <= _stems(c)
               and (not moves or min(values) < 0 or not _MOVES.isdisjoint(_stems(c)))
               and (limit is None or self._in_unit(limit, unit_of(self.result, [*self.path, 0, c])))]
        if not words:
            fit = [c for c in fit if c in cited] or fit
        fewest = min((len(_stems(c)) for c in fit), default=0) if words else 0
        fit = [c for c in fit if not words or len(_stems(c)) == fewest]
        return fit[0] if len(fit) == 1 else None

    def _in_unit(self, limit: TypedFigure | Resolved, unit: str | None) -> bool:
        return self.held.may_be(limit, unit) if isinstance(limit, TypedFigure) else split(limit.unit) == split(unit)

    def _says(self, clause: str, numbers: list[TypedFigure | Resolved], column: str, true: set[int], of: set[int],
              kind: str) -> str:
        """What holds, and of which rows, for the writer."""
        words = re.sub(r"#(\d+)", lambda m: n.text if isinstance(n := numbers[int(m[1])], TypedFigure)
                       else braced(n.ref), clause)
        words = re.sub(r"§([\d.]+)", lambda m: " and ".join(self.names[int(i)] for i in m[1].split(".")), words)
        ref = ref_to(self.result.id, list(self.path))
        shown = of - true if kind in ("all", "most", "rest") else true
        rows = [f"{self.names[i]} ({{{ref}[{self.rows[self.names[i]][0]}].{column}}})" for i in sorted(shown)[:SHOWN]]
        more = f" and {len(shown) - SHOWN} more" if len(shown) > SHOWN else ""
        which = f". {'Not so' if shown != true else 'So'}: {', '.join(rows)}{more}" if rows else ""
        return (f"'{' '.join(words.split())}': by {column} it is true of {len(true)} of the {len(of)} rows of "
                f"{braced(ref)}{' that are left' if kind == 'rest' else ''}{which}. Say that, or which rows or time "
                "you mean")


def _rows_in(text: str) -> set[int]:
    return {int(i) for rows in re.findall(r"§([\d.]+)", text) for i in rows.split(".") if i}


def _how_many(said: str | None, numbers: list[TypedFigure | Resolved]) -> int | None:
    """A number of rows; None when none is said, -1 for one that is something else, such as an amount."""
    if said is None or said == "one":
        return None if said is None else 1
    number = numbers[int(said[1:])]
    plain = number.kind is None if isinstance(number, TypedFigure) else split(number.unit)[0] in ("count", "number")
    return int(number.value) if plain and number.value == int(number.value) else -1  # type: ignore[arg-type]


def _is_so(value: float, parts: dict[str, str], numbers: list[TypedFigure | Resolved]) -> bool:
    sign = -1 if "down" in parts else 1
    size = abs(value) if "moved" in parts else sign * value
    if "flat" in parts:
        return equal(value, 0)
    if "near" in parts:
        return abs(value) <= float(numbers[int(parts["near"][1:])].value)  # type: ignore[arg-type]
    if "limit" not in parts:
        return size > 0
    limit = float(numbers[int(parts["limit"][1:])].value)  # type: ignore[arg-type]
    directed = not {"up", "down", "moved"}.isdisjoint(parts)
    limit = abs(limit) if directed else limit
    same = equal(size, limit)
    if "more" in parts or "least" in parts:
        return "least" in parts if same else size > limit
    return (size > 0 or not directed) and ("most" in parts if same else size < limit)


class Counting:
    """The lists a submission may speak of: what it cites is read first, and all else that is held where that says
    nothing."""

    def __init__(self, held: Held, ctx: CheckContext) -> None:
        self.held, self.ctx = held, ctx

    @cached_property
    def _lists(self) -> list[list[_List]]:
        cited = {r.id for r in self.held.cited}
        return [list(self._of(self.held.cited)), list(self._of(r for r in self.held.every if r.id not in cited))]

    def _of(self, results: Iterable[Result]) -> Iterator[_List]:
        for result in results:
            for path, rows in walk(result.value, []) if not result.outside else ():
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows) or \
                        any(isinstance(key, int) for key in path):
                    continue
                found = resolve(ref_to(result.id, path), self.held.results)
                called = next((c for c in (rows[:1] and rows[0]) if _tells_apart([r.get(c) for r in rows])), None)
                if found is None or not is_whole(found) or called is None:
                    continue
                by_name = {row[called]: (i, row) for i, row in enumerate(rows) if row[called].lower() not in TOTALS}
                entry = self.ctx.pack.dictionary.tools.get(result.source or "") if self.ctx.pack else None
                told = entry.lists.get(".".join(map(str, path))) if entry else None
                nouns = _stems(f"{called} {path[-1] if path else ''} {result.source} {(told and told.row) or ''}")
                figures = {s for c, value in rows[0].items() if is_number(value) for s in _stems(c)}
                if len(by_name) > 1:
                    yield _List(self.held, result, tuple(path), by_name, frozenset(nouns - figures))

    def said_in(self, text: str) -> Iterator[tuple[int, int, Counted]]:
        """Each part of a text that counts the rows of a list and can be read one way only: where its sentence stands,
        and what holds."""
        for start, sentence in sentences(text) if is_english(self.ctx.display.locale) else ():
            if not _MAY_COUNT.search(sentence):
                continue
            said = BRACED.sub(lambda m: found.value if (found := resolve(m.group(1), self.held.results)) is not None
                              and isinstance(found.value, str) else m.group(0), sentence)
            for lists in self._lists:
                readings: dict[int, list[Counted]] = defaultdict(list)
                for i, reading in (one for each in lists for one in enumerate(each.read(said))):
                    if reading is not None:
                        readings[i].append(reading)
                for same in readings.values():
                    right = next((r for r in same if r.holds), None)
                    if right is not None or len({r.key for r in same}) == 1:
                        yield start, start + len(sentence), right or same[0]
                if readings:
                    break


def _tells_apart(values: list[Any]) -> bool:
    """Whether a column names each row, and no two alike."""
    names = [v.casefold() for v in values if isinstance(v, str) and 0 < len(v) <= LONGEST_NAME]
    return len(names) == len(values) == len(set(names))


@check("counts")
def counts(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """What a sentence says of a whole list is true of its rows."""
    counting = Counting(ctx.held(obj), ctx)
    return [Issue("counts", path, reading.says) for path, text in text_parts(obj)
            for _, _, reading in counting.said_in(text) if not reading.holds]
