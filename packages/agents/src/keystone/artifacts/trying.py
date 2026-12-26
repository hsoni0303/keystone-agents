"""An app opened and used in a browser before anybody gets it: whether its code runs, whether it shows something, and
whether what it shows comes from its data. For that the same page is opened with other data too: a figure that stays as
it was, whatever the data says, was typed into the page (G2). Nothing has to be guessed from the code."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import replace
from typing import Protocol, runtime_checkable

from keystone.artifacts.material import Material
from keystone.artifacts.page_data import varied
from keystone.artifacts.pages import App, build, lines_before_script
from keystone.computer.pages import Drawn, Seen
from keystone.core.errors import KeystoneError
from keystone.verify.protocols import Grading, Issue

log = logging.getLogger("keystone.artifacts")
MOST_SAID = 5
_BLANKS = re.compile(r"\bundefined\b|\bNaN\b|\[object \w+\]|\bInvalid Date\b")
_NUMBER = re.compile(r"\d(?:[\d.,]*\d)?")


@runtime_checkable
class Browser(Protocol):
    """Opens pages nobody vouches for: in a place of its own, with no network and nothing in it that is a person's."""

    async def open(self, pages: Sequence[str]) -> list[Seen]:
        """Each page (HTML) opened and used."""
        ...

    async def draw(self, page: str, width: int, height: int, *, only_look: bool = False) -> Drawn:
        """The sheets of a design as pictures and a PDF, with what can't be read on them; `only_look`: only that."""
        ...


async def tried(app: App, material: Material) -> Grading:
    """What goes back to the writer; and what is left open when no browser could tell."""
    if material.browser is None:
        return Grading(open=[Issue("tried", "", "the page has not been opened in a browser before it was handed over")])
    others = [replace(app, data=varied(app.data, n)) for n in (0, 1)]
    try:
        seen, *with_others = await material.browser.open([build(one) for one in (app, *others)])
    except KeystoneError as exc:
        log.warning("a page could not be tried: %s", exc.advice)
        return Grading(open=[Issue("tried", "", f"the page could not be tried in a browser: {exc.message}")])
    wrong = [*_failures(seen, app)] or [*_nothing(seen)] or [*_typed(seen, with_others, app, material)]
    return Grading(unmet=[Issue("artifact", place, why) for place, why in list(dict.fromkeys(wrong))[:MOST_SAID]])


def _failures(seen: Seen, app: App) -> Iterator[tuple[str, str]]:
    before = lines_before_script(app)
    code = app.script.splitlines()
    for one in seen.errors:
        line = (one.line or 0) - before
        where = f" (line {line} of `script`: {code[line - 1].strip()[:120]})" if 0 < line <= len(code) else ""
        yield "script", f"opened in a browser and used, the page fails: {one.message[:300]}{where}"


def _nothing(seen: Seen) -> Iterator[tuple[str, str]]:
    if not seen.lines:
        yield "", "opened in a browser, the page shows nothing"
    for line in seen.lines:
        if found := _BLANKS.search(line):
            yield "script", f"the page shows “{found.group()}” to its reader, in “{line[:80]}”"


def _typed(seen: Seen, others: Sequence[Seen], app: App, material: Material) -> Iterator[tuple[str, str]]:
    """Figures a reader sees that are the same with other data. In a long column of shares some are the same by chance:
    a figure counts as typed when at least half of those that stand in the same words stay as they were."""
    own, *changed = (_by_words(one.lines) for one in (seen, *others))
    rows = max((len(one["rows"]) for one in app.data["lists"].values()), default=0)
    told = set[str]()
    for line in dict.fromkeys(seen.lines):
        for typed, _ in material.typed(line):
            number = _NUMBER.search(line, typed.start, typed.end)
            if number is None or typed.text in told or typed.value in (0, 1):
                continue
            words = _words_around(line, number)
            stay = own[words].intersection(*(one.get(words, set()) for one in changed))
            if number.group() not in stay or 2 * len(stay) < len(own[words]):
                continue
            if line.strip() == number.group() and typed.value is not None and typed.value <= rows:
                continue  # by itself in its place: a row's number, or how many rows there are of something
            if typed.value is not None and typed.value <= seen.ticks:
                continue  # how many boxes there are to tick, or how many are still open
            told.add(typed.text)
            yield "", (f"the page shows “{typed.text}” in “{line[:80]}” whatever its data says, so it was typed into "
                       "the page. Take it from `data`, let the reader enter it, or leave it out")


def _by_words(lines: Sequence[str]) -> dict[tuple[str, str], set[str]]:
    """The numbers that stand in the same words."""
    found = defaultdict[tuple[str, str], set[str]](set)
    for line in lines:
        for number in _NUMBER.finditer(line):
            found[_words_around(line, number)].add(number.group())
    return found


def _words_around(line: str, number: re.Match[str]) -> tuple[str, str]:
    """A line without its numbers, parted where this one stands."""
    return _NUMBER.sub("#", line[:number.start()]), _NUMBER.sub("#", line[number.end():])
