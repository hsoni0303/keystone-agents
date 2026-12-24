"""Checks of an answer by code. Each says what it looked for and, when that isn't so, what it found."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import ConfigError
from keystone.core.units import is_number
from keystone.evals.cases import Expect, WantedFigure, WantedList
from keystone.evals.conversation import Turn
from keystone.evals.truths import TruthError, part
from keystone.verify.numbers import given_numbers, typed_figures

SHOWN = 300
_MARKS = re.compile(r"[*_`#|]+")
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "\u00a0": " ", "\u202f": " "})


class Finding(BaseModel):
    """One check of one run."""

    check: str
    ok: bool
    said: str = ""
    """Why not; or what a judge said."""


def plain(text: Any) -> str:
    """Words as they are compared: without marks of Markdown, in one case, with single spaces."""
    return " ".join(_MARKS.sub(" ", str(text).translate(_QUOTES)).casefold().split())


def short(text: Any) -> str:
    said = " ".join(str(text).split())
    return said if len(said) <= SHOWN else said[:SHOWN] + "…"


def place(name: Any, text: str) -> int | None:
    """Where a name stands in `plain` text, as whole words."""
    found = re.search(rf"(?<!\w){re.escape(plain(name))}(?!\w)", text)
    return found.start() if found else None


def _numbers(text: str, display: Display) -> Iterator[tuple[float, float]]:
    """Every number a text writes, and how far what it stands for may be from it by rounding."""
    yield from ((value, 0.0) for value in given_numbers(text, display))
    yield from ((f.value, f.step / 2) for f in typed_figures(text, display=display) if f.value is not None)


def _near(value: float, wanted: float, slack: float) -> bool:
    return abs(value - wanted) <= slack + 1e-9 * max(1.0, abs(wanted))


def _figure(raw: Any, turns: Sequence[Turn], display: Display) -> Finding:
    wanted = raw if isinstance(raw, WantedFigure) else WantedFigure.model_validate(
        raw if isinstance(raw, dict) else {"value": raw})
    value, check = wanted.value, f"figure {wanted.value}"
    cited = [f.value for t in turns for f in t.figures if wanted.table or not f.in_table]
    cells = [cell for t in turns for rows in t.tables for row in rows for cell in row.values()]
    if not is_number(value):
        def holds(among: Iterable[Any]) -> bool:
            return any(str(c) == str(value) or place(value, plain(c)) is not None for c in among)

        in_cells = holds(cells)
        there = holds(cited) or (wanted.table and in_cells)
    else:
        slack = wanted.slack()

        def near(numbers: Iterable[tuple[float, float]]) -> bool:
            return any(_near(n, value, slack + rounding) for n, rounding in numbers)

        in_cells = near(n for cell in cells for n in _numbers(str(cell), display))
        there = near((float(c), 0) for c in cited if is_number(c)) or (wanted.table and in_cells)
        if not there and near(n for t in turns for n in _numbers(t.words, display)):
            return Finding(check=check, ok=wanted.typed, said="" if wanted.typed else
                           "it stands in the text, and no result is cited for it")
    if there:
        return Finding(check=check, ok=True)
    return Finding(check=check, ok=False, said=(
        "it stands in a table only (`table: true` lets it)" if in_cells else f"not in the answer: {_text(turns)}"))


def _text(turns: Sequence[Turn]) -> str:
    return short(" / ".join(t.text for t in turns) or "(no answer)")


def _listed(raw: Any, turns: Sequence[Turn]) -> Finding:
    wanted = WantedList.model_validate(raw if isinstance(raw, dict) else {"items": raw})
    names = [plain(i) for i in wanted.items]
    check = "list " + ", ".join(map(str, wanted.items))
    in_tables: set[str] = set()
    for rows in (rows for t in turns for rows in t.tables):
        for column in {k for r in rows for k in r}:
            held = [plain(r.get(column, "")) for r in rows]
            in_tables.update(held)
            if held == names or (not wanted.ordered and sorted(held) == sorted(names)):
                return Finding(check=check, ok=True)
    text = plain("\n".join(t.words for t in turns))
    places = {name: place(name, text) for name in names}
    said = []
    unsaid = [i for i in wanted.items if places[plain(i)] is None]
    if beside := [str(i) for i in unsaid if plain(i) in in_tables]:
        said.append(f"only in a table with others: {', '.join(beside)}")
    if missing := [str(i) for i in unsaid if plain(i) not in in_tables]:
        said.append(f"missing: {', '.join(missing)}")
    if extra := [str(i) for i in wanted.among or [] if plain(i) not in names and place(i, text) is not None]:
        said.append(f"too many: {', '.join(extra)}")
    order = [p for p in places.values() if p is not None]
    if wanted.ordered and order != sorted(order):
        said.append("in another order")
    return Finding(check=check, ok=not said, said="; ".join(said) + (f". {_text(turns)}" if said else ""))


def _words(expect: Expect, turns: Sequence[Turn]) -> Iterator[Finding]:
    words, text = (plain("\n".join(parts)) for parts in ([t.words for t in turns], [t.text for t in turns]))
    for wanted in expect.contains:
        any_of = wanted if isinstance(wanted, list) else [wanted]
        there = any(plain(w) in words for w in any_of)
        yield Finding(check=f"says {' or '.join(map(str, any_of))}", ok=there, said="" if there else _text(turns))
    for word in expect.excludes:
        there = plain(word) in text
        yield Finding(check=f"doesn't say {word}", ok=not there, said=_text(turns) if there else "")
    if expect.matches is not None:
        there = any(re.search(expect.matches, t.text) for t in turns)
        yield Finding(check=f"matches {expect.matches}", ok=there, said="" if there else _text(turns))


def _data(expect: Expect, turn: Turn) -> Iterator[Finding]:
    for path, wanted in expect.data.items():
        try:
            there = part(turn.data, path)
        except TruthError:
            there = None
        yield Finding(check=f"{path} is {wanted}", ok=there == wanted, said="" if there == wanted else f"it is {there}")


def _kinds(what: str, wanted: Sequence[str] | None, there: Iterable[str]) -> Iterator[Finding]:
    """Each kind that is wanted; with an empty list, that there is none at all."""
    if wanted is None:
        return
    found = list(there)
    if not wanted:
        yield Finding(check=f"{what} none", ok=not found, said=f"there is {', '.join(found)}" if found else "")
    for one in wanted:
        yield Finding(check=f"{what} {one}", ok=one in found,
                      said="" if one in found else f"there is {', '.join(found) or 'none'}")


def check_answer(expect: Expect, turns: Sequence[Turn], display: Display = DEFAULT_DISPLAY) -> list[Finding]:
    """What of `expect` code can check on these answers. `$truth` is filled in already. `display`: how the project
    writes numbers."""
    last = turns[-1]
    try:
        found = [_figure(f, turns, display) for f in expect.figures]
        found += [_listed(expect.list_, turns)] if expect.list_ is not None else []
    except ValidationError as exc:
        raise ConfigError(f"what the case expects can't be read: {exc.errors()[0]['msg']}") from exc
    found += [*_words(expect, turns), *_data(expect, last)]
    if expect.flagged is not None:
        flags = [f for t in turns for f in t.flags]
        found.append(Finding(check="given with a flag" if expect.flagged else "fully checked",
                             ok=bool(flags) is expect.flagged, said="; ".join(flags)))
    if expect.asks is not None:
        asked = [q for t in turns for q in t.asked_back]
        found.append(Finding(check="asks the person" if expect.asks else "asks nothing",
                             ok=bool(asked) is expect.asks, said="; ".join(asked)))
    found += _kinds("asks for a yes to", expect.approval, (a.tool for t in turns for a in t.approvals))
    found += _kinds("makes a file:", expect.files, (str(a.get("kind")) for t in turns
                                                    for a in t.data.get("artifacts") or []))
    found += _kinds("drafts a request:", expect.drafts, (str(r.get("kind")) for t in turns
                                                         for r in t.data.get("requests") or []))
    if last.waiting and not (expect.asks or expect.approval):
        found.append(Finding(check="answers", ok=False, said=(
            f"it asked the person something, and the case has no reply: {short('; '.join(last.asked_back))}")))
    elif not last.text and not last.waiting:
        found.append(Finding(check="answers", ok=False, said="it ended without an answer"))
    return found
