"""What words are that a person says into a call: a question, or something about what goes on already."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import Field
from rapidfuzz.fuzz import partial_ratio, ratio

from keystone.core.strict import Strict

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


Ask = Callable[[str, str, type[Judged]], Awaitable[Judged]]
"""Asks a small, quick model: a task, what was said, and the form it answers in."""


async def meaning(ask: Ask | None, said: str, goes_on: str, *, over: str = "") -> Meant:
    """What words mean while something goes on; `over`: what the call itself was saying meanwhile. When no model says
    so, they are something to add: nothing a person says is lost."""
    if ask is None:
        return "add"
    own = f" {OVER.format(' '.join(over.split()[-OVER_WORDS:]))}" if over.strip() else ""
    try:
        async with asyncio.timeout(WITHIN_S):
            judged = await ask(TASK, f"What goes on: {goes_on}{own}\n\nThey said: {said}", Judged)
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
    must be the very same: who says one of them at that moment is asked to say it again, by not being answered. More
    than the call has said is somebody speaking, also when its words are among them."""
    a, b = plain(heard), plain(said)
    alike = partial_ratio if len(a) <= len(b) else ratio
    return bool(a and b) and (f" {a} " in f" {b} " if few(a) else alike(a, b) >= ECHO)
