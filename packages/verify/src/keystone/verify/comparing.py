"""Comparisons a text makes and doesn't state in `claims`: they would reach the reader unchecked. Only a sentence that
cites a figure is looked at, and only its wording: whether it is true is for the claim to show. English words only."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence

from pydantic import BaseModel

from keystone.core.references import BRACED, bare, resolve
from keystone.core.results import Results
from keystone.verify.claims import place_of
from keystone.verify.protocols import CheckContext, Issue, check
from keystone.verify.schemas import Claim, text_parts

NO_STATEMENTS = frozenset({"open_questions", "assumptions", "next_steps", "not_covered", "not_mine", "scope"})
"""Parts of an answer or report that ask, propose or explain."""
LONGEST_SHOWN = 160
"""Characters of a sentence that are said back to its writer."""
_SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[\"“'(*A-Z{])|\n+")
_SUPPOSED = re.compile(r"\b(?:if|whether|would|could|might)\b", re.IGNORECASE)
_THRESHOLD = r"(?! (?:\d|one\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b|nine\b|ten\b|a\b|an\b))"
"""After "more than": a number that is typed is a limit somebody set, a reference is the figure compared with."""
COMPARING = re.compile(
    r"\b(?:highest|lowest|largest|biggest|smallest|fewest|greatest|busiest|quietest|longest|shortest|cheapest|dearest|"
    r"fullest|emptiest|fastest|slowest|strongest|weakest|heaviest|lightest|best|worst|"
    r"the (?:most|least)(?! (?:recent|likely|important|common)\b)|"
    r"(?:more|less|fewer|higher|lower|larger|bigger|greater|smaller|better|worse|longer|shorter|cheaper|dearer|faster|"
    r"slower|stronger|weaker|heavier|lighter|fuller|emptier) than" + _THRESHOLD + r"|"
    r"(?:ahead|short) of|outsells?|outsold|exceeds?|exceeded|overtakes?|overtook|trails?|trailed|"
    r"(?:sits?|stands?|lies?|is|are|was|were|comes?|came) (?:just |well |far )?(?:above|below|behind) (?=[\w{])|"
    r"(?:over|under|within|inside|outside|past|beyond|breaks?|busts?|keeps? to|keeping to) "
    r"(?:the |its |their |your |our |that |this |both )?(?:\w+ ){0,2}?"
    r"(?:budgets?|limits?|lines?|caps?|allowances?|targets?|plans?)|"
    r"(?:over|under) (?:it|them|both|that)\b|fits?(?! (?:\d|\{|for\b|up\b))|"
    r"rose|risen|rises|grew|grown|grows|climbed|fell|fallen|falls|dropped|shrank|"
    r"(?:nearly|almost) (?:all|every|none)|most of|the majority|about half|a minority)\b", re.IGNORECASE)


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text) if part.strip()]


def _plain(text: str) -> str:
    return " ".join(text.split()).casefold().rstrip(".")


def unstated(texts: Iterable[tuple[str, str]], claims: Sequence[Claim], results: Results
             ) -> Iterator[tuple[str, str, str]]:
    """Where a sentence compares, the word that does it, and the sentence. A claim covers a sentence when one holds the
    other's words, or when both name the same reference; a sentence that compares twice needs two."""
    stated = [(_plain(c.says), {bare(ref) for ref in (*c.figures, c.rows, c.than) if isinstance(ref, str)})
              for c in claims]
    for path, text in texts:
        for sentence in sentences(text):
            words = [word.group(0) for word in COMPARING.finditer(BRACED.sub("{}", sentence))]
            if not words or _SUPPOSED.search(sentence):
                continue
            refs = {ref for ref in BRACED.findall(sentence)
                    if (found := resolve(ref, results)) is not None and found.is_figure}
            plain = _plain(sentence)
            covered = sum(bool(refs & named) or (bool(says) and (says in plain or plain in says))
                          for says, named in stated)
            if refs and covered < min(len(words), 2):
                yield path, words[covered], sentence


_A_OF_B = re.compile(r"\{([^{}\n]+)\} (?:of|out of|against) (?:the |its |an? )?(?:planned |budget of )?\{([^{}\n]+)\}")


def _of_another(text: str, results: Results) -> Iterator[tuple[str, str]]:
    """"{a} of {b}" where the two stand in different rows and columns of one list: the part of one thing and the whole
    of another."""
    for match in _A_OF_B.finditer(text):
        places = [place_of(found) for ref in match.groups() if (found := resolve(ref, results)) and found.is_figure]
        part, whole = places if len(places) == 2 else (None, None)
        if part and whole and part[0] == whole[0] and part[1] != whole[1] and part[2] != whole[2]:
            yield match[1], match[2]


@check("comparisons")
def comparisons(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """Every comparison is stated, so that `claims` can hold it against the results. Said once: words can compare in
    ways that no claim states. An answer of your own that has no `claims` is not asked for any."""
    crossed = [Issue("comparisons", path, f"{{{part}}} is no part of {{{whole}}}: they are of different rows. Take "
                                          "both from the row the words are about")
               for path, text in text_parts(obj) for part, whole in _of_another(text, ctx.results)]
    claims: list[Claim] | None = getattr(obj, "claims", None)
    if claims is None:
        return crossed
    texts = ((path, text) for path, text in text_parts(obj) if re.split(r"[.\[]", path)[0] not in NO_STATEMENTS)
    return [*crossed, *(
        Issue("comparisons", path, f"\"{sentence[:LONGEST_SHOWN]}\" compares (\"{word}\") and no entry of `claims` "
                                   "states it: state it there, or leave the comparison out", once=True)
        for path, word, sentence in unstated(texts, claims, ctx.results))]
