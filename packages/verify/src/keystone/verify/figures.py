"""Typed figures (G2): numbers the model wrote itself instead of citing. One that is certainly one held figure is
replaced by its reference; any other is refused with the reason. A number is matched with the unit it is written with:
that 7 stands somewhere in the results says nothing about "Lake 7" or "7 people".

Outside text is the exception: a number that stands in a web hit or document passage that the same text cites
(`Result.outside`), with the same unit, is a quote of that source, not a typed figure: "leave it 20 minutes
({w1.results[0].url})" passes when that hit's words say "20 minutes". Said once with its source, it may be named again
elsewhere in the same answer, with the same word after it: "inside the 48 hours"."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from itertools import pairwise
from typing import Any

from keystone.core.display import Display, figure
from keystone.core.references import BRACED, OPENED, Token, bare, find_result, resolve, strings
from keystone.core.results import Results
from keystone.core.units import is_number, split
from keystone.core.wording import rises
from keystone.verify.held import LONGEST_NAME, Held, HeldFigure, is_named_after
from keystone.verify.numbers import CURRENCY, CURRENCY_CODES, DASH, SIGN_AFTER, TypedFigure, in_digits, quantity_word
from keystone.verify.shares import share_refused

BESIDE_WORDS, GLOSS_WORDS = 1, 6
"""Words that may stand between two writings of one figure: side by side, and with one of them in brackets."""
SAID_BEFORE = 20
"""Characters before a figure that are said back to its writer."""
_BARE = re.compile(r"(?<![\w{.\[])[a-z][a-z_]*\d+(?:\.[A-Za-z_]\w*|\[\d+\])+(?![\w}\[])")
_VALUE = re.compile(rf"[-+\u2212~\u2248]?\s?(?:[{CURRENCY}]\s?|(?:{CURRENCY_CODES})\s)?\d")
_BREAK = re.compile(r"[\d.,;:!?\n{}]")
_LIST_BREAK = re.compile(r"[\d.;:!?\n{}]")  # a comma goes on with a list of parts
SENTENCE_END = re.compile(r"[.!?;:](?=\s|$)|\n")
_SIGN_BEFORE = re.compile(rf"([{CURRENCY}])\s?$")
_SCALE_AFTER = re.compile(rf"\s?(%|{SIGN_AFTER}|(?:percent|per cent|{CURRENCY_CODES}|k|M|bn)\b)")
_TIME_AFTER = re.compile(rf"[\s{DASH}]?(minutes?|hours?|days?|weeks?|months?|years?)\b(?!\s+(?:on|over|to|by|ago)\b)")
_COUNTED = {True: re.compile(r"[\s-]{1,2}([^\W\d_]{3,})"), False: re.compile(r"[\s-]{1,2}([^\W\d_]{4,})")}
_NEXT = re.compile(r"[\s-]([^\W\d_]{4,})")
"""The word after a number, which says what it counts. After one in words a short one ("two in") says nothing."""
_TWICE = re.compile(r"(\{[^{}]+\})((?:\s+[^\W\d_]+)?)\s*,\s*\1(?=\s*\))")
"""A figure and then its reference, as in a footnote, once both are the reference: "({a} loans, {a})"."""
_WORD_AFTER = re.compile(r"\s?(days?|units?|kg)\b")


def cited_item(value: Any, keys: list[Token]) -> Any:
    """The item a reference points into: `results[0].url` -> the hit `results[0]`; no list index -> everything."""
    last = max((i for i, k in enumerate(keys) if isinstance(k, int)), default=-1)
    node = value
    for key in keys[: last + 1]:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return value
    return node


def _says(words: str, typed: TypedFigure, quantities: Collection[str], display: Display) -> bool:
    """Whether a source's words carry a figure, as written or in another writing of the same ("€14.6 million" for "14.6
    million euros")."""
    said = re.search(rf"(?<![\w.,]){re.escape(typed.text)}(?!\w|[.,]\d)", words, re.IGNORECASE)
    if said or typed.kind is None:
        return bool(said)
    there = in_digits(words, frozenset(quantities), display)
    # "14.6 million euros, against 11.9 million": the currency is said once for both
    meant = {"scaled"} if typed.kind == "money" and any(one.in_unit_of(typed) for one in there) else set()
    return any(one.value == typed.value and (one.in_unit_of(typed) or one.kind in meant) for one in there)


def said_by(typed: TypedFigure, held: Held) -> str | None:
    """The reference that cites the page or passage whose words carry a typed figure, of all that was read."""
    for result in held.every:
        if not (result.outside and result.is_source and isinstance(result.value, dict)):
            continue
        for part, field in (("passages", "text"), ("results", "url")):
            for i, item in enumerate(result.value.get(part) or []):
                if isinstance(item, dict) and item.get(field) and any(
                        _says(words, typed, held.quantities, held.display) for words in strings(item)):
                    return f"{{{result.id}.{part}[{i}].{field}}}"
    return None


def _cited_words(text: str, results: Results, *, whole: bool = False) -> Iterator[tuple[str, str]]:
    """What the web hits and passages say that a text cites, each with its result, and a text it cites from any other
    result (`whole`: every longer text of a result it cites)."""
    for match in BRACED.finditer(text):
        if (found := find_result(match.group(1), results)) is None:
            continue
        result, keys = found
        said: Iterable[str]
        if result.outside and result.is_source:
            said = strings(cited_item(result.value, keys))
        elif whole:
            said = [words for words in strings(result.value) if len(words) > LONGEST_NAME]
        else:
            cited = resolve(match.group(1), results)
            said = [cited.value] if cited is not None and isinstance(cited.value, str) else []
        yield from ((result.id, words) for words in said)


def named_again(typed: TypedFigure, text: str, cites: str, held: Held) -> bool:
    """Whether a typed figure stands in the words of something the same answer cites elsewhere (`cites`), with the same
    unit or before the same word: "the 48-hour limit" after "up to 48 hours before", "two large bags" after "2 bags"."""
    if typed.kind is not None and typed.value is not None and any(
            _says(words, typed, held.quantities, held.display) for _, words in _cited_words(cites, held.results)):
        return True
    after = _COUNTED[typed.text[-1:].isdigit()].match(text, typed.end)
    if after is None:
        return False
    number = {re.escape(typed.text), *([f"{typed.value:g}"] if typed.value is not None else [])}
    counted = {after.group(1), *(m[1] for m in [_NEXT.match(text, after.end())] if m)}
    what = "|".join(re.escape(word.removesuffix("s")) for word in counted)
    said = re.compile(rf"(?<![\w.,])(?:{'|'.join(number)})[\s-]{{1,2}}(?:{what})s?(?!\w)", re.IGNORECASE)
    return any(said.search(words) for _, words in _cited_words(cites, held.results, whole=True))


def quoted_from(typed: TypedFigure, text: str, held: Held) -> str | None:
    """The source a typed figure is quoted from: a web hit, passage or other text this same text cites whose words
    carry the figure. None when none says it."""
    return next((source for source, words in _cited_words(text, held.results)
                 if _says(words, typed, held.quantities, held.display)), None)


def _near(a: tuple[int, int], b: tuple[int, int], text: str, *, breaks: re.Pattern[str] = _BREAK) -> bool:
    """Whether two writings of a figure stand together: a word apart, or one in brackets after what the other says."""
    first, last = sorted((a, b))
    gap = text[first[1]:last[0]]
    if breaks.search(gap):
        return False
    return len(gap.split()) <= (GLOSS_WORDS if "(" in gap and text[last[1]:last[1] + 1] == ")" else BESIDE_WORDS)


def beside_reference(typed: TypedFigure, equal: list[HeldFigure], text: str) -> re.Match[str] | None:
    """The reference right beside a typed figure that shows the same figure: the reader would read it twice."""
    refs = {f.ref for f in equal}
    return next((m for m in BRACED.finditer(text)
                 if m.group(1) in refs and _near((typed.start, typed.end), m.span(), text)), None)


def without_braces(text: str, held: Held) -> tuple[str, list[str]]:
    """`text` with braces taken off what is a value and no reference ("{71.5%}", "{North store}"): it is then judged
    as what it is, typed text, so it is linked where one figure is certain and refused with the figures it may be
    where not. A word in braces that no result says stays: it is a reference missing its result."""
    notes = []

    def one(match: re.Match[str]) -> str:
        said = match.group(1).strip()
        if not (_VALUE.match(said) or said.casefold() in held.texts):
            return match.group(0)
        notes.append(f"'{match.group(0)}' is a value, not a reference: its braces were taken off")
        return said

    return BRACED.sub(one, text), notes


def closed(text: str, results: Results) -> str:
    """`text` with the brace closed after each reference that was only opened and names something held. A square bracket
    typed in place of the brace goes."""
    def one(match: re.Match[str]) -> str:
        ref = match["ref"].rstrip(".")
        after = match["ref"][len(ref):]
        if ref.count("]") > ref.count("["):
            ref = ref.removesuffix("]")
        return match.group(0) if resolve(ref, results) is None else f"{{{ref}}}{after}"

    return OPENED.sub(one, text)


def sourced(text: str, results: Results) -> str:
    """`text` with a page cited as what it is: `{w1}`, or its address typed out, becomes `{w1.url}`."""
    pages = {r.id: str(r.value["url"]) for r in results.all()
             if r.outside and isinstance(r.value, dict) and isinstance(r.value.get("url"), str)}
    text = BRACED.sub(lambda m: f"{{{m[1].strip()}.url}}" if m[1].strip() in pages else m[0], text)
    for id, url in pages.items():
        text = re.sub(rf"(?<![\w/<\"])(?<!\]\(){re.escape(url)}(?![\w/?#&=%-])", f"{{{id}.url}}", text)
    return text


def link_figures(text: str, held: Held) -> tuple[str, list[str]]:
    """`text` with each typed figure that is certainly one held figure replaced by its reference, and each reference
    written without its braces put in them. Returns the new text and notes on what was changed."""
    changes: list[tuple[int, int, str]] = []
    for typed in held.typed(text):
        if quoted_from(typed, text, held) or held.counts_few(typed, text):
            continue
        equal = held.equal(typed)
        ref, beside = held.certain(typed, equal, text), beside_reference(typed, equal, text)
        if beside is not None and text[:beside.start()].endswith("("):  # its source, as in a footnote
            changes.append((typed.start, _ends(typed, equal), beside.group(1)))
        elif ref is not None and beside is None:
            changes.append((typed.start, _ends(typed, equal), ref))
    changes += [(m.start(), m.end(), m.group(0)) for m in _BARE.finditer(text)
                if (found := resolve(m.group(0), held.results)) is not None and found.is_figure]
    notes = [f"'{text[a:b]}' linked to {{{ref}}}" for a, b, ref in sorted(changes)]
    for a, b, ref in sorted(changes, reverse=True):
        text = f"{text[:a]}{{{ref}}}{text[b:]}"
    return _TWICE.sub(r"\1\2", text), notes


def _ends(typed: TypedFigure, equal: list[HeldFigure]) -> int:
    """Where the figure ends that a reference takes the place of. A word that only names it stays, for code writes no
    unit there."""
    if any(is_named_after(f, typed) for f in equal):
        return typed.start + max(i for i, c in enumerate(typed.text, 1) if c.isalnum() and not c.isalpha())
    return typed.end


def _shown(refs: list[HeldFigure], held: Held) -> str:
    return ", ".join(f"{{{f.ref}}} ({figure(f.value, f.unit, held.display)})" for f in refs[:4])


def why_refused(typed: TypedFigure, text: str, held: Held) -> str | None:
    """What is wrong with a typed figure and how to put it right; None when it may stand as typed."""
    if held.counts_few(typed, text):
        return None
    if typed.value is None:
        return share_refused(typed, text, held)
    equal = held.equal(typed)
    if (beside := beside_reference(typed, equal, text)) is not None:
        return f"it stands beside {beside.group(0)}, which shows the same figure: keep the reference only"
    counted = held.counted(typed, text)
    if counted is not None and counted.complete:
        return None
    if equal and typed.value in held.said and all(f.value == typed.value for f in equal):
        return None  # the person's own number, and what is held says the same
    if held.certain(typed, equal, text) is None and (held.is_given(typed) or held.is_stated(typed)):
        return None
    if counted is not None:
        return f"{{{counted.ref}}} holds that many rows but is cut, so they are no count of the whole"
    if equal and typed.kind is None:
        return f"it is written without a unit and equals {_shown(equal, held)}: cite it if you mean that, else count " \
               "or calculate it and cite the result"
    if equal:
        return f"it matches several held figures: {_shown(equal, held)}; cite the one you mean"
    return "it matches no figure you hold; cite a reference, or calculate it first"


def typed_in(text: str, held: Held, cites: str = "", *, elsewhere: str = "") -> list[tuple[TypedFigure, str]]:
    """The figures typed in a text that may not stand there, each with what is wrong with it. `cites`: references that
    count as if the text named them, such as the one its figure is written beside. `elsewhere`: all that the answer
    says, for a figure it has given with its source already."""
    found = []
    for typed in held.typed(text):
        if quoted_from(typed, f"{text} {cites}", held) or \
                named_again(typed, text, elsewhere, held):
            continue
        if (why := why_refused(typed, text, held)) is None:
            continue
        if not held.equal(typed) and (source := said_by(typed, held)) is not None:
            why = f"cite the source that says it in the same sentence, {source}, and it stays as written"
        found.append((typed, why))
    return found


def figures_twice(text: str, held: Held) -> list[tuple[str, str]]:
    """Two references side by side that are one measure and read the same ("between {a} and {b}", both 20 days): the
    pair says nothing. Three or more in a row are a list of parts, where two may well be equal."""
    refs = list(BRACED.finditer(text))
    runs: list[list[re.Match[str]]] = []
    for ref in refs:
        if runs and _near(runs[-1][-1].span(), ref.span(), text, breaks=_LIST_BREAK):
            runs[-1].append(ref)
        else:
            runs.append([ref])
    found = []
    for a, b in (run for run in runs if len(run) == 2):
        one, two = resolve(a.group(1), held.results), resolve(b.group(1), held.results)
        if one is None or two is None or not (one.is_figure and two.is_figure):
            continue
        fields = [re.sub(r"\[\d+\]", "[]", bare(r.ref)) for r in (one, two)]
        reads = [figure(r.value, r.unit, held.display) for r in (one, two)]
        if reads[0] == reads[1] and (fields[0] == fields[1] or one.result.id != two.result.id):
            found.append((text[a.start():b.end()], f"both read {reads[0]}: say it once"))
    return found


def said_again(text: str, held: Held) -> list[tuple[str, str]]:
    """One sentence that says a figure twice, or glosses a figure with another of its kind ("the same {a} loans came
    late ({b})"): the writer sees references, and not that the reader gets "90 ... (90)" or "90 ... (41)"."""
    found = []
    ends = [0, *(m.end() for m in SENTENCE_END.finditer(text)), len(text)]
    for start, end in pairwise(ends):
        refs = [(m, r) for m in BRACED.finditer(text, start, end) if (r := resolve(m.group(1), held.results))
                and is_number(r.value)]
        earlier: dict[str, re.Match[str]] = {}
        for i, (match, value) in enumerate(refs):
            written = text[earlier.get(match.group(1), match).start():match.end()]
            if match.group(1) in earlier:
                found.append((written, "one sentence says this figure twice: write it once"))
            elif i and text[:match.start()].endswith("(") and text[match.end():match.end() + 1] == ")":
                before, other = refs[i - 1]
                gap = text[before.end():match.start() - 1]
                if split(value.unit) == split(other.unit) and not re.search(r"[.,;:!?)\n]", gap) and \
                        0 < len(gap.split()) <= GLOSS_WORDS and value.value != other.value:
                    found.append((text[before.start():match.end() + 1], "the brackets give another figure for the same "
                                  "words: keep the one they mean, or say what the other is"))
            earlier.setdefault(match.group(1), match)
    return found


def units_beside_references(text: str, held: Held) -> list[tuple[str, str]]:
    """Units written beside a reference that shouldn't be, each with what to do instead. Beside a figure held without
    a unit a word may stand ("{f1.rows[0].leave} days"): nothing else would say it. A sign or a scale may not: "%"
    beside a held 0.91 would change what it says. Beside one held in days or kilometres no other measure may."""
    wrong = []
    for m in BRACED.finditer(text):
        found = resolve(m.group(1), held.results)
        if found is None or not found.is_figure:
            continue  # the `references` check says so
        kind, detail = split(found.unit)
        measured = kind == "days" or (kind == "quantity" and detail is not None)
        sign, scale = _SIGN_BEFORE.search(text, 0, m.start()), _SCALE_AFTER.match(text, m.end())
        word = _WORD_AFTER.match(text, m.end()) or (_TIME_AFTER.match(text, m.end()) if measured else None)
        end = word.end() if word else quantity[1] if measured and (
            quantity := quantity_word(text, m.end(), held.quantities)) else None
        if sign or scale:
            written = text[sign.start() if sign else m.start():scale.end() if scale else m.end()]
        elif end is not None:
            written = text[m.start():end]
        else:
            continue
        if measured or kind in ("money", "percent", "points"):
            wrong.append((written, f"it is held in a unit and code writes it ({figure(found.value, found.unit)}): "
                                   "write the reference alone"))
        elif sign or scale:
            wrong.append((written, "the figure is held without that unit: calculate it with `unit` and cite that, "
                                   "or write the reference alone"))
    return wrong


def signs_against(text: str, held: Held) -> list[tuple[str, str]]:
    """Figures below zero that the words say something rose by. A fall is written without its sign (`core.wording`)."""
    return [(text[max(0, m.start() - SAID_BEFORE):m.end()], f"{m.group(0)} is below zero: say that it fell")
            for m in BRACED.finditer(text) if (found := resolve(m.group(1), held.results)) is not None
            and is_number(found.value) and found.value < 0 and rises(text[:m.start()])]
