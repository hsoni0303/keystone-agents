"""An answer that somebody hears, a sentence at a time: each goes out as soon as it is written and passed the checks
that a sentence can pass by itself, while the next one is written. What needs the whole answer (a comparison that is
stated further down, what is not covered) waits for it, and so does everything after it.

Before it answers, a model may say what it does next ("Let me look."). So of an answer in plain text nothing goes out
until a sentence cites something that was read."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler

from keystone.core.references import BRACED
from keystone.core.sentences import sentences

ALONE = frozenset({"references", "figures", "addresses", "comparisons", "counts", "names", "dates", "done"})
"""The checks that say something of a single sentence."""
OPENING = re.compile(r'"summary"\s*:\s*"((?:[^"\\]|\\(?:u[0-9a-fA-F]{4}|[^u]))*)("?)')
"""The first words of an answer in the arguments of a call, as far as they are written."""


class Parts(AsyncCallbackHandler):
    def __init__(self, tool: str | None, checked: Callable[[str], str | None], said: list[str],
                 say: Callable[[str], object]) -> None:
        """`tool`: the one that hands the answer in; None: it is written as text. `checked`: a sentence as its reader
        gets it, or None where it has to wait. `said`: what went out before, of a draft that was sent back; what is
        new is added."""
        self.tool, self.checked, self.said, self.say = tool, checked, said, say
        self._again()

    def _again(self) -> None:
        self._written, self._index, self._over = "", None, False
        self._seen = self._out = 0
        self._held: list[str] = []

    async def on_chat_model_start(self, *_: Any, **__: Any) -> None:
        self._again()

    async def on_llm_new_token(self, token: Any, *, chunk: Any = None, **_: Any) -> None:
        message = getattr(chunk, "message", None)
        if message is None or self._over:
            return
        if self.tool is None:
            self._written += str(message.text)
            opening, more, _rest = self._written.lstrip().partition("\n")
            self._take(opening, whole=bool(more))
            return
        for piece in getattr(message, "tool_call_chunks", None) or []:
            if piece.get("name"):
                self._index = piece.get("index") if piece["name"] == self.tool else None
                self._written = ""
            if self._index is not None and piece.get("index") == self._index:
                self._written += piece.get("args") or ""
        if (found := OPENING.search(self._written)) is not None:
            text, _, more = json.loads(f'"{found[1]}"', strict=False).lstrip().partition("\n")
            self._take(text, whole=bool(found[2] or more))

    def _take(self, text: str, *, whole: bool) -> None:
        there = sentences(text)
        for sentence in there[self._seen:None if whole else -1]:
            self._seen += 1
            if (said := self.checked(sentence)) is None:
                self._over = True
                return
            self._held.append(said)
            if self.tool is None and not self.said and not BRACED.search(sentence):
                continue
            for one in self._held:
                self._goes_out(one)
            self._held.clear()
        self._over = self._over or whole

    def _goes_out(self, sentence: str) -> None:
        self._out += 1
        if self._out <= len(self.said):  # heard already, of the draft before; what differs now is for the whole answer
            self._over = self._over or self.said[self._out - 1] != sentence
        elif not self._over:
            self.said.append(sentence)
            self.say(sentence)
