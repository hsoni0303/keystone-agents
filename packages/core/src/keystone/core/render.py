"""Templates with references, rendered by code: `Revenue was {sales1.p1.total}` -> `Revenue was $4.2M`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from keystone.core.display import DEFAULT_DISPLAY, Display, figure
from keystone.core.references import BRACED, Resolved, resolve, source_address
from keystone.core.results import Results
from keystone.core.wording import Wording
from keystone.core.words import phrase

PAGED, UNRESOLVED = phrase("{file}, page {page}"), phrase("[unresolved: {}]")


@dataclass
class Rendered:
    text: str
    used: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    figures: dict[str, str] = field(default_factory=dict)


def render(template: str, results: Results, display: Display = DEFAULT_DISPLAY,
           significant: int | None = None) -> Rendered:
    """Replace every reference with its rendered value. One that names nothing stays visible, and one that names a list
    or a row says which; both are in `unresolved`, so nothing is dropped silently."""
    out = Rendered(text="")
    paged: set[str] = set()
    sources: set[str] = set()

    def one(ref: str, *, target: bool = False) -> str:
        found = resolve(ref, results)
        if found is None:
            out.unresolved.append(ref)
            return display.say(UNRESOLVED, ref)
        if isinstance(found.value, list | dict):
            out.unresolved.append(ref)
            return f"[{_outline(found)}]"
        if found.result.id not in out.used:
            out.used.append(found.result.id)
        source = source_address(found)
        if source is not None:
            if target:  # "[the fees]({w1.passages[2].text})": the address belongs there
                shown = f"{source[0]}#page={source[1]}" if source[1] else source[0]
            else:
                shown = source_words(source, display)
                sources.add(shown)
                if source[1]:
                    paged.add(source[0])
        else:
            shown = figure(found.value, found.unit, display, significant)
        out.figures[ref] = shown
        return shown

    wording, at = Wording(display), 0
    for match in BRACED.finditer(template):
        ref, out.text, at = match.group(1), out.text + template[at:match.start()], match.end()
        shown = one(ref, target=out.text.endswith("]("))
        if ref in out.figures:
            out.text, fits, used = wording.fitted(out.text, shown, template[at:], resolve(ref, results))
            out.figures[ref], shown, at = fits or shown, fits, at + used
        out.text += shown
    out.text += template[at:]
    if any((found := resolve(ref, results)) is not None and found.value is None for ref in out.figures):
        out.text = out.text.replace(f" ({display.null})", "")  # "not cancelled ({p1.cancelled})": nothing to show
    out.text = _named_once(out.text, sources, paged, display)
    return out


def _named_once(text: str, sources: set[str], paged: set[str], display: Display) -> str:
    for source in sources:  # "as refunds.md ({s1.passages[0].text}) says" names it once
        text = re.sub(rf"({re.escape(source)}[*_`\"”’']*) \({re.escape(source)}\)", r"\1", text)
    before = display.say(PAGED, file="", page="")  # ", page "
    lead = re.escape(before.lstrip(", "))
    # "({f1.file}, {f1.passages[1].text})" names the file once, "page {f1.passages[1].text}" the page
    for name in map(re.escape, paged):
        text = re.sub(rf"(?i:\b({lead})){name}{re.escape(before)}(?=\d)", r"\1", text)
        text = re.sub(rf"{name}, (?={name}{re.escape(before)})", "", text)
    return text


def in_cell(text: str) -> str:
    """A text as it stands in a cell of a markdown table: on one line, its bars no borders."""
    return re.sub(r"\s*[\r\n]\s*", " ", text.strip()).replace("|", "\\|")


def source_words(source: tuple[str, int | None], display: Display) -> str:
    """Where a text can be read (`source_address`), as a person reads it."""
    name, page = source
    return display.say(PAGED, file=name, page=page) if page else name


def _outline(found: Resolved) -> str:
    """What stands behind a reference to a list or a row, for a reader: "tours: 4", "bookings 2". Mostly it was meant as
    the source of the sentence before it."""
    names = [token for token in found.path if isinstance(token, str)] or [found.result.source or found.result.kind]
    name = names[-1].replace("_", " ")
    if isinstance(found.value, list):
        return f"{name}: {len(found.value)}"
    return f"{name} {found.path[-1] + 1}" if found.path and isinstance(found.path[-1], int) else name
