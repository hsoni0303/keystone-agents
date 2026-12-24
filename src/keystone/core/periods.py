"""Which period a tool's figures cover: said by code from what the pack declares, never by the model. A total of sales
means nothing without the days it was added up over; a stock level has none, and nothing is said."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from keystone.core.display import Display, figure
from keystone.core.pack import ToolEntry, Window
from keystone.core.references import BRACED, field_path, find_result, rests_on
from keystone.core.results import Result, Results
from keystone.core.words import phrase

EVERY = "*"
BETWEEN, SINCE, UNTIL = phrase("{} to {}"), phrase("since {}"), phrase("up to {}")
CUT = {(True, False): phrase("{period} (data only from {first})"),
       (False, True): phrase("{period} (data only up to {last})"),
       (True, True): phrase("{period} (data only from {first} up to {last})")}
"""By whether the data begins later than the period, and whether it ends before it."""


def _named(path: str | None, value: Any, args: dict[str, Any]) -> Any:
    """What a result says under a dotted name, or else the argument of that name it was read with."""
    if not path:
        return None
    node = value
    for key in path.split("."):
        node = node.get(key) if isinstance(node, dict) else None
    return node if node is not None else args.get(path)


def day_of(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _words(window: Window, value: Any, args: dict[str, Any], fresh_at: datetime | None, display: Display) -> str | None:
    if window.over:
        named = {name: _named(name, value, args) for name in BRACED.findall(window.over)}
        if any(v is None for v in named.values()):
            return None
        return BRACED.sub(lambda m: str(named[m.group(1)]).replace("_", " "), window.over)
    start, end = (day_of(_named(path, value, args)) for path in (window.from_, window.to))
    first, last = day_of(_named(window.data_from, value, args)), fresh_at.date() if fresh_at else None

    def said(day: date) -> str:
        return figure(day.isoformat(), "date", display)

    words = display.say(BETWEEN, said(start), said(end)) if start and end else \
        display.say(SINCE, said(start)) if start else display.say(UNTIL, said(end)) if end else None
    if words is None:
        return None
    late = {"first": said(first)} if first and start and first > start else {}
    early = {"last": said(last)} if last and end and last < end else {}
    return display.say(CUT[bool(late), bool(early)], period=words, **late, **early) if late or early else words


def periods_of(entry: ToolEntry | None, value: Any, args: dict[str, Any], fresh_at: datetime | None,
               display: Display) -> dict[str, str]:
    """The period of each field that covers one, in words; `*` for every field."""
    out: dict[str, str] = {}
    for window in entry.period if entry else []:
        applies = all(args.get(name) == wanted for name, wanted in window.when.items())
        if applies and (words := _words(window, value, args, fresh_at, display)):
            out |= {field: words for field in window.fields or [EVERY] if field not in out}
    return out


def _covers(result: Result, field: str) -> list[str]:
    """The period of one field; of a whole list or result, those of all in it."""
    known = result.periods
    exact = [words for name, words in known.items() if name == field or field.startswith(f"{name}.")]
    inside = [words for name, words in known.items() if name.startswith(f"{field}.") or not field]
    return exact or inside or ([known[EVERY]] if EVERY in known else [])


def covered(refs: Iterable[str], results: Results) -> dict[str, list[str]]:
    """The periods that the figures cited cover, by the source they were read from. What was worked out from other
    results covers what those do."""
    out: dict[str, list[str]] = {}
    for ref in refs:
        found = find_result(ref, results)
        if found is None:
            continue
        cited, keys = found
        for result in rests_on(cited, results):
            field = field_path(keys) if result.id == cited.id else ""
            said = out.setdefault((result.source or "").replace("_", " "), []) if result.periods else []
            said += [words for words in _covers(result, field) if words not in said]
    return {source: said for source, said in out.items() if said}


def in_words(periods: dict[str, list[str]]) -> str | None:
    """One line on the periods an answer's figures cover."""
    every = list(dict.fromkeys(words for said in periods.values() for words in said))
    if len(every) == 1:
        return every[0]
    return "; ".join(f"{source}: {', '.join(said)}" for source, said in periods.items()) or None
