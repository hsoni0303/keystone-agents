"""Texts that leave the chat: what a request, a mail or an event says. Whoever reads them can't look up what they rest
on. So a figure in them is one that code put there, or one that the person, the project or a cited source gave; and a
day, a time or a quote is one that stands in what is held."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Sequence
from datetime import date
from typing import Any

from keystone.core.addresses import GivenAddresses, safe_text
from keystone.core.clock import today
from keystone.core.errors import KeystoneError
from keystone.core.references import BRACED, cited_results, find_all
from keystone.core.render import render
from keystone.core.run import RunContext
from keystone.verify.brackets import without_footnotes
from keystone.verify.days import held_days, is_known, wrong_weekdays
from keystone.verify.figures import closed, link_figures, typed_in
from keystone.verify.held import Held
from keystone.verify.numbers import NAMED, QUOTED, days_pattern, mask, written_numbers


def settled(text: str, ctx: RunContext, said: Collection[float], cites: Sequence[str] = (), *,
            link: bool = True) -> tuple[str, list[str]]:
    """The text with each figure that is certainly a held one cited, and what is wrong with the rest. `said`: the
    numbers it may use as they are; `cites`: what other parts of the same request or mail cite. Without `link` nothing
    is cited for the writer: a number with no words around it is only known by its value."""
    text = closed(text, ctx.results)
    held = Held(ctx.results, cited_results([*find_all(text), *cites], ctx.results), display=ctx.display, said=said,
                rules=ctx.pack.figures if ctx.pack is not None else None)
    if link:
        text, _ = without_footnotes(link_figures(text, held)[0], held)
    wrong = [f"'{typed.text}' is typed: {why}" for typed, why in typed_in(text, held, " ".join(
        f"{{{ref}}}" for ref in cites))]
    now = today(ctx)
    wrong += [f"'{words}' is typed, and nothing you hold says it: cite it, or leave it out"
              for words in _unknown(text, held, now)]
    return text, wrong + [f"'{words}' is typed: {why}" for words, why in wrong_weekdays(text, held, now)]


def written_out(text: str, ctx: RunContext, messages: Sequence[Any], said: Collection[float], cites: Sequence[str] = (),
                *, what: str = "text", error: type[KeystoneError] = KeystoneError) -> tuple[str, list[str]]:
    """The text as its reader gets it, with its references filled in, and the places it cites. Refused when a figure,
    a day or an address in it has no source."""
    text, wrong = settled(text, ctx, said, cites)
    if wrong:
        raise error("; ".join(wrong).replace(" is typed", f" is typed in the {what}"),
                    fix="a number that stands in what you quote: name that in `quoted_from`")
    shown = render(text, ctx.results, ctx.display)
    if shown.unresolved:
        raise error(f"{{{shown.unresolved[0]}}} in the {what} names no figure or text that is held")
    if lost := safe_text(shown.text, GivenAddresses(ctx, messages))[1]:
        raise error(f"nobody gave the address {lost[0][:200]} in the {what}", fix="leave it out")
    return shown.text.strip(), BRACED.findall(text)


def _unknown(text: str, held: Held, now: date) -> Iterator[str]:
    """The days, times, numbered things and quotes with a number in them that stand nowhere."""
    plain, days = mask(text, BRACED), days_pattern(held.display)
    for match in (m for pattern in (days, NAMED, QUOTED) for m in pattern.finditer(plain)):
        words = match.group(0).strip("\"'“” ")
        numbers = written_numbers(words, held.display) or set(map(float, re.findall(r"\d+", words)))
        if numbers <= held.said or any(words.casefold() in there for there in held.texts):
            continue
        if match.re is not days or ":" in words or not is_known(words, {now, *held_days(held)}, held.display):
            yield words
