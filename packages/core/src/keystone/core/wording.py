"""How a figure put in by code fits the words around it. Whoever wrote them saw a reference and not its value: "down
{p1.change}" must not read "down -1.2%", nor "{p1.left} over budget" "-320 over budget", nor
"{p1.share}%" "12%%", nor "Harbour {p1.branch}" "Harbour Harbour"."""

from __future__ import annotations

import re
from datetime import date, datetime

from keystone.core.daynames import MONTH_NAMES, SHORT_MONTHS, is_english
from keystone.core.display import Display, as_moment
from keystone.core.references import Resolved, source_address
from keystone.core.units import CURRENCY_SIGNS, is_number

_LEADS = r"\s+(?:by\s+|of\s+|between\s+)?(?:about\s+|around\s+|only\s+|just\s+|another\s+|a\s+further\s+)?[*_(]*$"
_FALLS = re.compile(r"\b(?:down|fell|fallen|falling|falls?|lost|loses?|loss|losses|dropp(?:ed|ing)|drops?|"
                    r"declin(?:ed?|es|ing)|decreas(?:ed?|es|ing)|shrank|slipped|slid|sank|reduction|lower(?=\s+by))"
                    + _LEADS, re.IGNORECASE)
_RISES = re.compile(r"\b(?:up|rose|rises|risen|rising|gain(?:s|ed)?|grew|grown|grows|climbed|increas(?:ed?|es|ing))"
                    + _LEADS, re.IGNORECASE)
_AND_ANOTHER = re.compile(r"(?!.*\b(?:up|rose|gained|grew|climbed|increased|changed|moved|to|from)\b)"
                          r"[^.;:!?\n]*(?:\band|,|&)\s*(?:(?:\w+\s+){1,3}by\s+)?", re.IGNORECASE)
"""Between two figures of one fall: "fell {a} at Harbour and {b} at Hill"."""
_ASIDE = re.compile(r"\([^()]*\)")
_FROM_HIGH = re.compile(r"\s+from(?=\s+(?:its|the|their|a|an)\s+(?:[\w-]+\s+){0,2}(?:high|peak|record)\b)")
_SAYS_WHICH_WAY = re.compile(r"%?\s+(?:below|beneath|under|(?:less|lower|cheaper) than"
                             r"|(?:(?:minute|hour|day|week|month|year)s?\s+)?(?:off|away|ago|to go))\b", re.IGNORECASE)
_REST = re.compile(r"(?:^|_)(?:left|remaining|remainder|rest|balance|available|headroom|spare)(?:_|$)", re.IGNORECASE)
"""Fields that are below zero when too much was used."""
_OVER = re.compile(r"\s+(?:over|above|beyond|past)(?=\s*(?:[.,;:!?)]|$)|\s+(?:what|budget|plan)\b"
                   r"|\s+(?:[\w-]+\s+){1,3}(?:budget|plan|line|limit|allowance|ceiling|cap)\b)|\s+(?:short|too much)\b",
                   re.IGNORECASE)
_OVER_BY = re.compile(r"\b(?:over(?:spent|run|drawn)?|exceed(?:s|ed|ing)?|short)\b[^.;:!?\n]{0,40}\bby\s+[*_(]*$",
                      re.IGNORECASE)
_PERCENT = re.compile(r"\s?(?:%|per\s?cent\b)", re.IGNORECASE)


def rises(before: str) -> bool:
    """Whether the words before a figure say that something went up by it."""
    return _RISES.search(before) is not None


def _is_rest(found: Resolved) -> bool:
    names = [token for token in found.path if isinstance(token, str)]
    return bool(names) and _REST.search(names[-1]) is not None


class Wording:
    """Puts the figures of one text in, one after the other."""

    def __init__(self, display: Display) -> None:
        self.display = display
        self._fell_at = -1

    def fitted(self, text: str, shown: str, after: str, found: Resolved | None
               ) -> tuple[str, str, int]:
        """The text so far and the figure, as they go together, and how much of what comes `after` it says already."""
        if found is None or source_address(found) is not None:
            return text, shown, 0
        if isinstance(found.value, str):
            return self._name(text, shown, after, found)
        used = 0
        if is_number(value := found.value) and value < 0 and is_english(self.display.locale) and ">" not in shown:
            fell_too = self._fell_at >= 0 and _AND_ANOTHER.fullmatch(_ASIDE.sub("", text[self._fell_at:])) is not None
            if _SAYS_WHICH_WAY.match(after):
                shown = shown.replace("-", "", 1)  # 11.7% below the average, 76 days off
            elif _FALLS.search(text) or fell_too:
                shown = shown.replace("-", "", 1)
                self._fell_at = len(text) + len(shown)
            elif _is_rest(found) and (_OVER.match(after) or _OVER_BY.search(text)):
                shown = shown.replace("-", "", 1)  # 320 over budget, where -320 is left
            elif (high := _FROM_HIGH.match(after)) is not None:
                shown, used = f"{shown.replace('-', '', 1)} below", high.end()
        if text[-1:] in CURRENCY_SIGNS and shown.lstrip("-").startswith(text[-1]):
            text = text[:-1]
        unit = "%" if shown.endswith("%") else shown.rpartition(" ")[2]
        if unit == "%":
            twice = _PERCENT.match(after)
        else:
            twice = re.match(rf"\s{unit}\b", after, re.IGNORECASE) if unit.isalpha() and unit != shown else None
        used = twice.end() if twice is not None else used
        return text, shown, used

    def _name(self, text: str, shown: str, after: str, found: Resolved) -> tuple[str, str, int]:
        in_brackets = text.endswith("(") and after.startswith(")")
        before = text[:-1].rstrip() if in_brackets else text.rstrip()
        if in_brackets and self._says_day(before, found.value):
            return before, "", 1
        if not re.search(rf"(?<!\w){re.escape(shown)}[*_]*$", before, re.IGNORECASE) or not shown[:1].isalpha():
            return text, shown, 0
        return (before, "", 1) if in_brackets else (before, "", 0)

    def _says_day(self, text: str, value: str) -> bool:
        """Whether the sentence says this day already: "the 24 December close"."""
        day = as_moment(value)
        if not isinstance(day, date) or isinstance(day, datetime):
            return False
        names = {MONTH_NAMES[day.month - 1], SHORT_MONTHS[day.month - 1]}
        month = "|".join(re.escape(n) for n in sorted({*names, *map(self.display.say, names)}, key=len, reverse=True))
        said = rf"\b(?:{day.day}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{month})|(?:{month})\.?\s+{day.day})\b" \
               rf"(?!,?\s+(?!{day.year})\d{{4}})"
        return re.search(said, re.split(r"[.!?]\s|\n", text)[-1], re.IGNORECASE) is not None
