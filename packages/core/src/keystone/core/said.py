"""What code hears in words: that something was done, or that a question asks for longer work. Keystone knows how
English says it; a pack adds its people's languages (`words.yaml`), and all of them hold at once."""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

from pydantic import Field, RootModel, model_validator

from keystone.core.sentences import sentences
from keystone.core.strict import Strict

_I_HAVE = r"\bI(?:['’]ve| have)(?: now| just| already| also)? "
_TELLS = r"\bI(?:['’]ll| will) (?:tell you|let you know|get back to you|report back|come back to you) " \
         r"(?:when|once|as soon as)\b"
_SET_UP = _I_HAVE + r"set (?:\w+ ){0,4}?up\b"
DOES: dict[str, tuple[str, ...]] = {
    "starts": (_I_HAVE + r"(?:started|begun|opened|kicked off|launched|handed)\b(?! (?:with|by|from|out)\b)",
               _TELLS, _SET_UP),
    "arranges": (_I_HAVE + r"(?:scheduled|arranged|proposed)\b", _TELLS, _SET_UP,
                 r"\bI(?:['’]ll| will) (?:remind you|check (?:\w+ ){0,3}?(?:every|each)|keep an eye)\b"),
    "remembers": (r"\bI(?:['’]ll| will) remember\b(?![^.]*\b(?:this|our) (?:chat|conversation)\b)",
                  _I_HAVE + r"(?:remembered|memori[sz]ed|saved (?:that|this|it)(?: as)? (?:a|your) (?:\w+ )?"
                  r"(?:skill|preference))\b"),
    "changes": (_I_HAVE + r"(?:stopped|cancell?ed|paused|resumed)\b",),
}
"""How somebody says that they did what a tool does (`ToolMeta.does`)."""
_IS_SO = re.compile(r"\b(?:is|are|(?:has|have) been)(?: now)? "
                    r"(?:stopped|cancell?ed|paused|resumed|deleted|removed|renamed)\b|\bnow called\b", re.IGNORECASE)
_ORDERS = re.compile(r"\b(?:stop|cancel|pause|resume|delete|remove|drop|get rid of|turn off|call off|end|rename|"
                     r"(?:call|name) (?:it|that|them))\b",
                     re.IGNORECASE)
"""A change said without who made it ("it is deleted"). It may be news of the world too (a train that is cancelled), so
it counts only after somebody asked for such a change."""
_LOOK_INTO = r"(?:analy[sz]e|research|investigate|dig into|do a deep dive)\b(?! (?:says?|shows?|finds?|paper)\b)"
_A_REPORT = r"(?:analysis|report|study|dossier|deep dive|deck|presentation)"
LONGER: tuple[str, ...] = (
    rf"(?:^|[.,;:!]\s*|\b(?:please|to|you|and|then|now|let['’]?s) ){_LOOK_INTO}",
    r"\b(?:in[- ]depth|deep research|thorough(?:ly)?|comprehensive(?:ly)?)\b",
    r"(?:^|[.,;:!]\s*)(?!(?:what|which|who|how|is|are|does|do you|anything)\b)[^.?!;]*\bin the background\b",
    rf"\b(?:write|make|do|prepare|create|draft|give me|send me|i need|i want|i['’]d like)\b[^.?!]{{0,40}}\b{_A_REPORT} "
    r"(?:on|of|about|into|for)\b")
AT_ONCE: tuple[str, ...] = (
    r"\b(?:quick(?:ly)?|brief(?:ly)?|at once|here in (?:the|this) chat|in this chat)\b",
    r"\bin (?:one|a|two|a few|a couple of) (?:short )?(?:line|sentence|word|minute)s?\b")
"""How a question asks for work that takes a while, and what takes that back."""
_ONLY_IF = re.compile(r"\b(?:if|unless|whether|once|when|before|until|should|would|could|shall)\b", re.IGNORECASE)


class Words(Strict):
    """One language's words, as regular expressions; case makes no difference."""

    does: dict[str, list[str]] = Field(default_factory=dict, description=(
        "by what a tool does (`starts`, `arranges`, `remembers`, `changes`, or your own tool's `does`): how an answer "
        "says that it was done"))
    longer: list[str] = Field(default_factory=list, description="how a question asks for work that takes a while")
    at_once: list[str] = Field(default_factory=list, description="how it asks for a short answer all the same")

    @model_validator(mode="after")
    def _readable(self) -> Words:
        for text in (*self.longer, *self.at_once, *(t for texts in self.does.values() for t in texts)):
            try:
                re.compile(text)
            except re.error as exc:
                raise ValueError(f"'{text}' is no regular expression: {exc}") from None
        return self


class PackWords(RootModel[dict[str, Words]]):
    """By language: `{de: {does: {starts: ["ich habe .* gestartet"]}}}`."""

    root: dict[str, Words] = Field(default_factory=dict)


@lru_cache(maxsize=512)
def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(text, re.IGNORECASE)


def found(texts: Iterable[str], said: str) -> re.Match[str] | None:
    return next((m for text in texts if (m := _pattern(text).search(said)) is not None), None)


def claimed(text: str, words: PackWords | None = None, asked: str = "") -> list[tuple[str, set[str]]]:
    """The sentences that say something was done, each with what that may be. A question is none, nor what holds only
    if something else does. `asked`: what the answer is to."""
    ways = {does: list(texts) for does, texts in DOES.items()}
    for own in words.root.values() if words else ():
        for does, texts in own.does.items():
            ways.setdefault(does, []).extend(texts)
    if _ORDERS.search(asked) and not asked.rstrip().endswith(("?", "？")):
        ways["changes"].append(_IS_SO.pattern)
    said = []
    for sentence in sentences(text):
        if sentence.rstrip("\"'”»)*_ ").endswith(("?", "？")):
            continue
        may_be = {does for does, texts in ways.items()
                  if (m := found(texts, sentence)) is not None and not _ONLY_IF.search(sentence, 0, m.start())}
        if may_be:
            said.append((sentence, may_be))
    return said


def longer_work(question: str, words: PackWords | None = None) -> bool:
    """Whether a question asks for work that takes a while, and not for a short answer."""
    own = list(words.root.values()) if words else []
    return found([*LONGER, *(t for w in own for t in w.longer)], question) is not None \
        and found([*AT_ONCE, *(t for w in own for t in w.at_once)], question) is None
