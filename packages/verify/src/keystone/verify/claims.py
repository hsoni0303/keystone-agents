"""Claim check (G7): what an answer's words claim beyond its figures ("the most", "nearly all", "rose every month"),
stated as structure and executed by code over the held results. A refusal says what holds, by reference: the writer
rewords from it, and no figure is given away to be typed."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, NamedTuple

from keystone.core.digits import Writing, digits_pattern, read_digits
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.ids import kind as result_kind
from keystone.core.reconcile import equal
from keystone.core.references import (
    Resolved,
    bare,
    braced,
    find_result,
    is_whole,
    path_text,
    resolve,
    unresolved_reason,
)
from keystone.core.results import Results
from keystone.core.units import comparable, is_number
from keystone.verify.schemas import SHARE, Claim, is_reference

SAME_WITHIN = 0.05
"""How far apart two figures may be that words call about the same, as a share of the larger."""
SHARES: dict[str, tuple[str, Callable[[float], bool]]] = {
    "all": ("all of it", lambda s: s > 1 or equal(s, 1)),
    "nearly_all": ("from 90%", lambda s: s > 0.9 or equal(s, 0.9)),
    "most": ("over 50%", lambda s: s > 0.5 and not equal(s, 0.5)),
    "about_half": ("40% to 60%", lambda s: 0.4 - 1e-12 <= s <= 0.6 + 1e-12),
    "a_minority": ("under 50%", lambda s: s < 0.5 and not equal(s, 0.5)),
    "few": ("to 10%", lambda s: s < 0.1 or equal(s, 0.1)),
    "none": ("none of it", lambda s: equal(s, 0)),
}
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}(?!\d)")
_CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
_LIMIT = re.compile(r"-?\d+(?:\.\d+)?\s?%?")


_RANKS = ("second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_RANK = re.compile(rf"\b({'|'.join(_RANKS)})[- ](?:\w+est|most|least)\b", re.IGNORECASE)


class Unclear(ValueError):
    """Why a claim can't be executed as it is stated."""


class Side(NamedTuple):
    """One of the figures compared: a held one, or a limit somebody set ("more than 2 seats")."""

    ref: str
    value: float
    unit: str | None


class Cell(NamedTuple):
    """A figure in one row of a held list."""

    over: str
    row: int
    column: str
    value: float
    unit: str | None
    held: Resolved


def _held(ref: str, results: Results) -> Resolved:
    found = resolve(ref, results)
    if found is None:
        raise Unclear(unresolved_reason(ref, results))
    return found


def _ordered(value: Any, unit: str | None) -> tuple[float, str | None] | None:
    """A value as a number that can be compared, and its unit. A day and a time of day are such values too."""
    if is_number(value):
        return float(value), unit
    if not isinstance(value, str):
        return None
    said = value.strip()
    if clock := _CLOCK.fullmatch(said):
        return float(int(clock[1]) * 60 + int(clock[2])), "clock"
    if not _DAY.match(said):
        return None
    try:
        at = datetime.fromisoformat(said)
    except ValueError:
        return None
    return at.replace(tzinfo=at.tzinfo or UTC).timestamp(), "datetime"


def _figure(ref: str, results: Results) -> Side:
    """A figure by its reference, or a limit that is typed."""
    if _LIMIT.fullmatch(said := bare(ref)):
        return Side(said, float(said.rstrip("% ")), None)
    found = _held(ref, results)
    if (value := _ordered(found.value, found.unit)) is None:
        raise Unclear(f"{braced(ref)} is no figure")
    return Side(found.ref, *value)


def place_of(found: Resolved) -> tuple[str, int, str] | None:
    """The list a value stands in, its row, and its column; None for one that is in no list."""
    at = next((i for i in reversed(range(len(found.path))) if isinstance(found.path[i], int)), None)
    if at is None:
        return None
    path = path_text(found.path[:at])
    return f"{found.result.id}.{path}" if path else found.result.id, int(found.path[at]), path_text(found.path[at + 1:])


def _column(ref: str, results: Results, column: str | None = None) -> tuple[str, str]:
    """The list and the column a reference names: by the column, by any cell of it, or by the list when the `column` is
    known."""
    place = place_of(found) if (found := resolve(ref, results)) else None
    if place:
        return place[0], column if column is not None else place[2]
    over, _, last = bare(ref).rpartition(".")
    return (over, last) if column in (None, last) else (bare(ref), str(column))


def _cell(over: str, row: int, column: str, results: Results) -> Cell | None:
    found = resolve(f"{over}[{row}]" + (f".{column}" if column else ""), results)
    value = _ordered(found.value, found.unit) if found else None
    return Cell(over, row, column, *value, found) if found and value else None


def _cells(over: str, column: str, results: Results) -> list[Cell]:
    """The figures of a list's column, in the order of its rows."""
    rows = _held(over, results).value
    if not isinstance(rows, list):
        raise Unclear(f"{braced(over)} is not a list")
    found = [cell for i in range(len(rows)) if (cell := _cell(over, i, column, results)) is not None]
    if not found:
        raise Unclear(f"{braced(over)} has no figures in column '{column}'")
    return found


def _named(claim: Claim, results: Results) -> list[Cell]:
    """The claim's figures, which must be cells of one column."""
    found = []
    for ref in claim.figures:
        place = place_of(_held(ref, results))
        cell = _cell(*place, results) if place else None
        if cell is None:
            raise Unclear(f"{braced(ref)} is no figure in a row of a list: '{claim.relation}' names cells, such as "
                          "{q1.rows[0].price}")
        found.append(cell)
    if len({c.column for c in found}) != 1:
        raise Unclear(f"'{claim.relation}' names figures of one column: one claim for each column")
    return found


def _whole(over: str, claim: Claim, results: Results, *, top: str | None = None) -> None:
    if not is_whole(_held(over, results), top=top):
        raise Unclear(f"{braced(over)} is a cut list (not every row is in it), so '{claim.relation}' over it can't be "
                      "said")


def _one_unit(units: Iterable[str | None], what: str) -> None:
    first, *rest = units
    if not all(comparable(first, unit) for unit in rest):
        raise Unclear(f"{what} are in different units and can't be compared")


def _names(found: Resolved, results: Results) -> dict[str, str]:
    """The words that name the thing a value is of, each by its reference: those of its row, or of its result."""
    place = place_of(found)
    head = f"{place[0]}[{place[1]}]" if place else found.result.id
    of = resolve(head, results)
    fields = of.value if of and isinstance(of.value, dict) else {}
    return {f"{{{head}.{k}}}": v.strip() for k, v in fields.items() if isinstance(v, str) and v.strip()}


def _said(found: Resolved, results: Results) -> str:
    """A figure by its reference and what names its row."""
    names = list(_names(found, results))[:2] if place_of(found) else []
    return braced(found.ref) + (f" ({' '.join(names)})" if names else "")


def _ranking(claim: Claim, results: Results) -> str | None:
    """`highest`, `lowest`: the figures named are the top (bottom) of their column, as many as are named."""
    named = _named(claim, results)
    column, high = named[0].column, claim.relation == "highest"
    lists = list(dict.fromkeys([*(c.over for c in named), *(_column(ref, results, column)[0] for ref in claim.among)]))
    left_out = {place[:2] for ref in claim.excluding if (place := place_of(_held(ref, results))) is not None}
    population = []
    for over in lists:
        _whole(over, claim, results, top=f"-{column}" if high else column)
        population += [c for c in _cells(over, column, results) if (c.over, c.row) not in left_out]
    if any((c.over, c.row) in left_out for c in named):
        raise Unclear("a row can't be both ranked and left out")
    _one_unit((c.unit for c in population), f"the rows of {' and '.join(map(braced, lists))}")
    if len(named) == 1 and (rank := _RANK.search(claim.says)):
        return _ranked(named[0], population, _RANKS.index(rank[1].lower()) + 2, claim.relation, results)
    top = sorted(population, key=lambda c: -c.value if high else c.value)[:len(named)]
    edge = top[-1].value
    outside = [c for c in named if not equal(c.value, edge) and (c.value < edge) == high]
    ordered = all(equal(c.value, t.value) for c, t in zip(named, top, strict=False))
    if not outside and (ordered or not claim.in_order):
        return None
    holds = f"the {claim.relation} by {column or 'value'} in {' and '.join(map(braced, lists))}: " \
            + ", ".join(_said(c.held, results) for c in top)
    return f"{', '.join(_said(c.held, results) for c in outside)} is not among {holds}" if outside else \
        f"the figures are not in that order. In order they are {holds}"


def _ranked(one: Cell, population: list[Cell], rank: int, relation: str | None, results: Results) -> str | None:
    """"The second cheapest": as many are before it as the word says, or as many different values."""
    before = [c.value for c in population
              if not equal(c.value, one.value) and (c.value > one.value) == (relation == "highest")]
    if rank - 1 in (len(before), len(set(before))):
        return None
    return f"{_said(one.held, results)} is not that: {len(before)} others come before it"


def _two(claim: Claim, results: Results, what: str) -> tuple[Side, Side]:
    refs = [*claim.figures, *([claim.than] if claim.than and len(claim.figures) == 1 else [])]
    if len(refs) != 2:
        raise Unclear(f"'{claim.relation}' names two figures: {what}")
    a, b = (_figure(ref, results) for ref in refs)
    _one_unit((a.unit, b.unit), f"{braced(a.ref)} and {braced(b.ref)}")
    return a, b


def _holds(relation: str | None, a: Side | Cell, b: Side) -> bool:
    if relation == "same":
        about = 0.0 if a.unit in ("clock", "datetime") else SAME_WITHIN * max(abs(a.value), abs(b.value))
        return equal(a.value, b.value) or abs(a.value - b.value) <= about
    return not equal(a.value, b.value) and (a.value > b.value) == (relation == "more")


def _compared(claim: Claim, results: Results) -> str | None:
    if claim.relation == "same" and len(claim.figures) > 2:
        first, *others = claim.figures
        return next((wrong for other in others if (wrong := _compared(
            claim.model_copy(update={"figures": [first, other]}), results))), None)
    a, b = _two(claim, results, "the first is compared with the second")
    if _holds(claim.relation, a, b):
        return None
    actual = "equal to" if equal(a.value, b.value) else "more than" if a.value > b.value else "less than"
    return f"{braced(a.ref)} is {actual} {braced(b.ref)}"


def _part_and_whole(claim: Claim, results: Results) -> tuple[Side, Side]:
    part, whole = _two(claim, results, "the part, then its whole")
    if not whole.value and part.value:
        raise Unclear(f"{braced(whole.ref)} is zero, so it is no whole")
    return part, whole


def _part_of(claim: Claim, results: Results) -> str | None:
    part, whole = _part_and_whole(claim, results)
    return None if part.value <= whole.value or equal(part.value, whole.value) else \
        f"{braced(part.ref)} is more than {braced(whole.ref)}: name the part first, then its whole"


def _share(claim: Claim, results: Results) -> str | None:
    """A share said in a word: of a whole, or of a list's rows."""
    if claim.rows:
        holds = SHARES[claim.relation.removeprefix(SHARE)][1]
        so, rows, of = _rows_so(claim, results, lambda n, all_: holds(n / all_))
        share = so / rows
    elif len(claim.figures) == 1:
        one = _figure(claim.figures[0], results)
        if one.value and (one.unit or "").split(":")[0] not in ("percent", "ratio"):
            raise Unclear(f"{braced(one.ref)} is no share: name the part, then its whole")
        share, of = one.value / (100 if one.unit == "percent" else 1), braced(one.ref)
    else:
        part, whole = _part_and_whole(claim, results)
        share, of = (part.value / whole.value if part.value else 0.0), f"{braced(part.ref)} of {braced(whole.ref)}"
    word = claim.relation.removeprefix(SHARE)
    if SHARES[word][1](share):
        return None
    fits = " and ".join(f"{SHARE}{name}" for name, (_, holds) in SHARES.items() if holds(share)) or "none of the words"
    return f"{of} is not {claim.relation} ({SHARES[word][0]}), but {fits}"


def _rows_so(claim: Claim, results: Results, fits: Callable[[int, int], bool]) -> tuple[int, int, str]:
    """How many of a list's rows have a figure that compares as `rows_are` with `than` (zero, when none is named), of
    how many, and which these are. `fits`: whether the words fit so many of them."""
    if claim.rows_are is None and claim.than and claim.rows:  # a word can only be the same as another
        alike = claim.model_copy(update={"rows_are": "same"})
        if _rows_saying(alike, *_column(str(claim.rows), results), results) is not None:
            claim = alike
    if claim.rows_are is None:
        raise Unclear(f"'{claim.relation}' of a list's rows says in `rows_are` how each figure compares with `than`")
    over, column = _column(str(claim.rows), results)
    if not over:
        raise Unclear(f"{claim.rows} names no list's column, such as {{q1.rows.price}}")
    if any(_column(ref, results)[0] != over for ref in claim.figures):
        raise Unclear("a share of a list's rows names the column in `rows` and no `figures`")
    rows, missing = len(_held(over, results).value), 0
    so = _rows_saying(claim, over, column, results)
    if so is None:
        cells = _cells(over, column, results)
        than = _figure(claim.than, results) if claim.than else Side("0", 0, None)
        _one_unit([*(c.unit for c in cells), than.unit], f"the rows of {braced(over)} and {claim.than}")
        so, missing = sum(_holds(claim.rows_are, c, than) for c in cells), rows - len(cells)
    if fits(so, rows) != fits(so + missing, rows):
        raise Unclear(f"{missing} of the {rows} rows of {braced(over)} have no {column}, and it depends on "
                      "them: query the rows that have one, and say the share is of those")
    _whole(over, claim, results)
    return so, rows, f"the rows of {braced(over)} whose {column} is {claim.rows_are} against {claim.than or 'zero'}"


def _count(claim: Claim, results: Results) -> str | None:
    """How many of a list's rows are so, as the words say it ("the only two")."""
    if not claim.rows or len(claim.figures) != 1:
        raise Unclear("'count' names in `figures` the one number the words say (4), and in `rows` the list's column it "
                      "is about, such as {q1.rows.price}")
    said = _figure(claim.figures[0], results).value
    so, rows, which = _rows_so(claim.model_copy(update={"figures": []}), results, lambda n, _: n == said)
    return None if so == said else f"{so} of the {rows} rows of the list are {which}, not {said:g}"


YES_NO = {"yes": True, "true": True, "1": True, "no": False, "false": False, "0": False}


def _rows_saying(claim: Claim, over: str, column: str, results: Results) -> int | None:
    """How many of a list's rows say in words what `than` says ("all of them in the Studio"); None when the column
    holds no words, or nothing is named to compare with."""
    rows = _held(over, results).value
    said = [row.get(column) for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if any(isinstance(one, bool) for one in said):
        meant = YES_NO.get((claim.than or "0").strip().casefold())
        if meant is None or claim.rows_are == ("more" if meant else "less"):  # nothing is more than a yes
            raise Unclear(f"{column} is yes in {said.count(True)} rows and no in {said.count(False)}: write "
                          "`rows_are`: same, and in `than` yes or no, whichever the words count")
        answer = Side("", float(meant), None)  # a yes is more than a no
        return sum(_holds(claim.rows_are, Side("", float(one), None), answer) for one in said if one is not None)
    if claim.rows_are != "same" or not claim.than:
        return None
    if not any(isinstance(text, str) for text in said):
        return None
    named = resolve(claim.than, results)
    than = bare(str(named.value if named is not None else claim.than)).casefold()
    return sum(str(text).strip().casefold() == than for text in said)


def _series(claim: Claim, results: Results) -> str | None:
    """`rising`, `falling`: every row from the first named to the last goes that way, not only those named."""
    named = _named(claim, results)
    first, last = named[0], named[-1]
    if len(named) < 2 or len({c.over for c in named}) > 1:
        raise Unclear(f"'{claim.relation}' names the first and the last figure of one list's run")
    step = 1 if last.row >= first.row else -1
    run = [_cell(first.over, i, first.column, results) for i in range(first.row, last.row + step, step)]
    if None in run:
        raise Unclear(f"a row between {braced(first.held.ref)} and {braced(last.held.ref)} has no figure")
    cells = [c for c in run if c is not None]
    _one_unit((c.unit for c in cells), "the rows of the run")
    moves = [(a, b) for a, b in pairwise(cells) if not equal(a.value, b.value)]
    against = [b for a, b in pairwise(cells) if equal(a.value, b.value)
               or (b.value > a.value) != (claim.relation == "rising")]
    if moves and not against:
        return None
    span = f"from {braced(first.held.ref)} to {braced(last.held.ref)}"
    if not moves:
        return f"{span} nothing moves"
    wrong = ", ".join(_said(c.held, results) for c in against[:4])
    return (f"{span} it is not {claim.relation} all the way: {wrong} {'is' if len(against) == 1 else 'are'} "
            f"not {'above' if claim.relation == 'rising' else 'below'} the one before. Say that, or compare the first "
            "with the last (more, less)")


def _row_saying(text: str, results: Results) -> Resolved | None:
    """The first held row with `text` as one of its words: a thing named as the results name it."""
    for over in (f"{r.id}.{where}" for r in results.all() for where in r.lists):
        found = resolve(over, results)
        for i, row in enumerate(found.value if found and found.is_list else ()):
            if isinstance(row, dict) and text in row.values():
                return resolve(f"{over}[{i}]", results)
    return None


def _same_thing(claim: Claim, results: Results) -> str | None:
    """Figures the words give as one thing's: of its row, or of a row or result that names the same thing. When no words
    name the thing, such as a total's, nothing can be held against it; a name no result holds is passed over."""
    if len(claim.figures) < 2:
        return None
    first, *others = claim.figures
    thing = resolve(first, results) or _row_saying(bare(first), results)
    if thing is None:
        if is_reference(first):
            raise Unclear(unresolved_reason(first, results))
        return _same_thing(claim.model_copy(update={"figures": others}), results)
    over, row, _ = place_of(thing) or (thing.result.id, None, "")
    names = {thing.value.strip()} if isinstance(thing.value, str) else set(_names(thing, results).values())
    if not names:
        return None
    wrong = []
    for found in (_held(ref, results) for ref in others):
        list_, at, _ = place_of(found) or (found.result.id, None, "")
        its_own = (list_, at) == (over, row) or list_.startswith(f"{over}[{row}].")
        if not its_own and (list_ == over or not names & set(_names(found, results).values())):
            wrong.append(_said(found, results))
    return f"{', '.join(wrong)} is not of {_said(thing, results)}: give each figure as what it is of" if wrong else None


def _did(claim: Claim, results: Results) -> str | None:
    """Words that say something was done for the person rest on its record."""
    if not claim.figures:
        raise Unclear("'did' names the record of what was done, such as {art1}; with none, nothing was done")
    for ref in claim.figures:
        found = find_result(ref, results)
        if found is None:
            raise Unclear(f"{braced(ref)} names no action held")
        if not result_kind(found[0].kind).action:
            return f"{braced(ref)} is not an action's record"
    return None


RELATIONS: dict[str, Callable[[Claim, Results], str | None]] = {
    "highest": _ranking, "lowest": _ranking, "more": _compared, "less": _compared, "same": _compared,
    **{SHARE + word: _share for word in SHARES}, "count": _count, "part_of": _part_of, "same_thing": _same_thing,
    "rising": _series, "falling": _series, "did": _did,
}


def _limit(ref: str | None, writing: Writing) -> str | None:
    """A typed limit as machines write it; a reference as it is."""
    number = re.fullmatch(rf"({digits_pattern(writing)})(\s?%?)", bare(ref or ""))
    read = list(read_digits(number[1], 0, len(number[1]), writing)) if number else []
    return read[0].raw + number[2] if number and len(read) == 1 else ref


def check_claim(claim: Claim, results: Results, display: Display = DEFAULT_DISPLAY) -> str | None:
    """None when the claim holds; otherwise why it doesn't, or why it can't be checked as stated."""
    writing = Writing.of(display)
    claim = claim.model_copy(update={"figures": [_limit(ref, writing) for ref in claim.figures],
                                     "than": claim.than if claim.rows_are == "same" else _limit(claim.than, writing)})
    try:
        return RELATIONS[claim.relation](claim, results)
    except Unclear as exc:
        return str(exc)
