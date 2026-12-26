"""What the checks still refuse at the end is taken out of an answer (`answer.refused: leave_out`), sentence by
sentence, and the answer says how many went."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from pydantic import BaseModel

from keystone.core.render import render
from keystone.core.specparts import CheckMode
from keystone.core.words import phrase
from keystone.verify.edits import holder_of, place_of
from keystone.verify.names import sentences
from keystone.verify.protocols import CheckContext, Issue
from keystone.verify.schemas import is_blank, text_parts
from keystone.verify.verifier import verify

LEFT_OUT = (phrase("{} statement is left out, as it could not be confirmed."),
            phrase("{} statements are left out, as they could not be confirmed."))
"""One of them, and any other number."""
NOTHING_LEFT = phrase("What was found could not be confirmed.")
BESIDE = ("claims", "caveats", "not_covered")
"""Parts that are no answer by themselves."""
_HANGS_ON_IT = re.compile(r"[\s*_-]*(?:that|this|these|those|it|they|which|so|therefore|thus|hence|as a result|"
                          r"the (?:rest|others?))\b", re.IGNORECASE)
"""How a sentence begins that means nothing without the one before it."""


def without_refused(obj: BaseModel, refused: Sequence[Issue], ctx: CheckContext, modes: Mapping[str, CheckMode],
                    heard: Sequence[str] = ()) -> tuple[BaseModel, list[Issue], int]:
    """The answer without the statements that are refused in it, what is still wrong with the rest, and how many
    statements went. `heard`: sentences that somebody has heard already, each with nothing against it but a claim about
    it: such a one stays, and what is wrong with the claim is said beside it."""
    strict = {name: mode for name, mode in modes.items() if mode == "send_back"}
    places = {i.path: place for i in refused if (place := place_of(i.path)) is not None}
    data, texts, gone = obj.model_dump(), dict(text_parts(obj)), 0
    stays = [sentence.casefold() for text in texts.values() for _, sentence in sentences(text)
             if heard and render(sentence.strip(), ctx.results, ctx.display).text in heard]
    places = {path: place for path, place in places.items() if not (
        place[0] == "claims" and len(place) > 1
        and any(data["claims"][place[1]]["says"].strip(" .").casefold() in sentence for sentence in stays))}
    claimed = [says for place in places.values() if place[0] == "claims" and len(place) > 1
               and (says := data["claims"][place[1]]["says"].strip(" .").casefold())]

    def is_refused(path: str, sentence: str) -> bool:
        alone = obj.model_dump()
        _put(alone, path, sentence)
        return any(says in sentence.casefold() for says in claimed) or any(
            i.path == path and not (i.once or i.style)
            for i in verify(type(obj).model_validate(alone), ctx, strict).refused)

    for path, text in texts.items():
        if path in places or any(says in text.casefold() for says in claimed):
            kept, went = _without(text, lambda sentence, at=path: is_refused(at, sentence))  # type: ignore[misc]
            _put(data, path, kept)
            gone += went
    for name, at in sorted({(str(p[0]), p[1]) for path, p in places.items() if path not in texts and len(p) > 1},
                           reverse=True):
        data[name].pop(at)
        gone += name != "claims"
    if not gone:
        return obj, list(refused), 0
    data = {name: [one for one in value if not is_blank(one)] if isinstance(value, list) else value
            for name, value in data.items()}
    if is_blank({name: value for name, value in data.items() if name not in BESIDE}):
        first, said = next(iter(data)), ctx.display.say(NOTHING_LEFT)
        data[first] = [said] if isinstance(data[first], list) else said
    left = verify(type(obj).model_validate(data), ctx, strict)
    if (told := next((name for name in ("not_covered", "caveats") if name in data), None)) is not None:
        getattr(left.obj, told).append(ctx.display.say(LEFT_OUT[gone != 1], gone))
    others = [replace(i, path="") for i in refused if i.check not in strict]
    return left.obj, [*others, *left.refused], gone


def _put(data: dict[str, Any], path: str, text: str) -> None:
    place = place_of(path) or ()
    holder_of(data, place)[place[-1]] = text


def _without(text: str, refused: Callable[[str], bool]) -> tuple[str, int]:
    """A text without its refused sentences and those that hang on one, and how many went."""
    kept, went, at, before = "", 0, 0, False
    for start, sentence in sentences(text):
        before = bool(sentence.strip()) and ((before and _HANGS_ON_IT.match(sentence) is not None) or refused(sentence))
        went += before
        kept, at = kept + text[at:start] + ("" if before else sentence), start + len(sentence)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"(?<=\S) {2,}", " ", kept)).strip(), went
