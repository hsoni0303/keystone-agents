"""What words are that a person says into a call: a question, or something about what goes on already."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Literal

from pydantic import Field
from rapidfuzz.fuzz import partial_ratio

from keystone.core.strict import Strict
from keystone.models import reply

if TYPE_CHECKING:
    from keystone.models import ModelProvider

log = logging.getLogger("keystone.voice")

FEW_WORDS, FEW_LETTERS = 3, 20
"""So little may be no question at all (`okay`, `thanks`, a cough that was taken for a word)."""
ECHO = 80
"""How alike, of 100, what is heard is to what the call says itself when it is that coming back."""
OVER_WORDS = 30
"""The last words of the call's own that may come back in what is heard."""
WITHIN_S = 6.0
"""Somebody waits: a model that takes longer is not waited for."""

Meant = Literal["stop", "instead", "add", "aside"]

TASK = """Someone talks with an assistant over a voice call. A machine wrote down what they said just now. Say what \
they want with it. You are told what goes on. You do not answer them.

- stop: the assistant should stop working or stop talking, and nothing more ("stop", "never mind", "that's enough").
- instead: they drop what goes on and want something different in its place ("no, tell me about March instead").
- add: anything else that they want something with: a question, a correction, a detail, or the rest of a sentence they \
were in the middle of.
- aside: they want nothing: a sign that they listen ("okay", "mm-hmm", "thanks"), or words meant for somebody else or \
picked up from the room.

If you are not sure whether they want something, choose add. They may speak any language."""
OVER = "While they spoke, the assistant itself was saying: “{}”. Words that sound like those may be its own voice, " \
       "picked up by the microphone and written down wrongly: that is aside."
"""A recognizer hears "I'm on it" come back as "I'm all", which is not alike enough for code to tell."""


class Judged(Strict):
    meant: Meant = Field(description="stop, instead, add or aside")


async def meaning(models: ModelProvider, model: str | None, said: str, goes_on: str, *, person: str,
                  over: str = "") -> Meant:
    """What words mean while something goes on; `over`: what the call itself was saying meanwhile. When no model says
    so, they are something to add: nothing a person says is lost."""
    own = f" {OVER.format(' '.join(over.split()[-OVER_WORDS:]))}" if over.strip() else ""
    try:
        async with asyncio.timeout(WITHIN_S):
            judged = await reply(models, model, TASK, f"What goes on: {goes_on}{own}\n\nThey said: {said}", Judged,
                                 person=person, effort="low")
    except Exception as exc:
        log.warning("what a caller meant could not be told: %s", exc)
        return "add"
    return judged.meant


def plain(text: str) -> str:
    """The words alone, to compare them."""
    return " ".join("".join(c if c.isalnum() else "" if c in "'’" else " " for c in text.casefold()).split())


def few(text: str) -> bool:
    return len(text.split()) <= FEW_WORDS and len(text) <= FEW_LETTERS


def is_echo(heard: str, said: str) -> bool:
    """Whether what was heard over the call's own voice is that voice, back from the person's loudspeaker. A few words
    must be the very same: who says one of them at that moment is asked to say it again, by not being answered."""
    a, b = plain(heard), plain(said)
    return bool(a and b) and (f" {a} " in f" {b} " if few(a) else partial_ratio(a, b) >= ECHO)
