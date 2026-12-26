"""A chat's name, chosen by a model from the chat's first questions: one short call beside the run, never part of it.
Until there is one, and when the call fails, the chat is called by its first question. Questions that don't say yet
what the chat is about ("hello") get no name; the next one tries again."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from langchain_core.messages import HumanMessage, SystemMessage

from keystone.core.display import Display
from keystone.core.principal import Principal
from keystone.core.tokens import THINK
from keystone.core.words import phrase
from keystone.models import calls_for

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.server")
LONGEST = 80
NO_SUBJECT = "none"
NEW_CHAT = phrase("New chat")
MARKS = "\"'“”‘’«»`*# "

ASK = """You name chats for a list of chats. You are shown the questions a chat began with. Reply with a name for the \
chat and nothing else: what it is about, in two to six words, without quotation marks or a full stop. Write it in the \
language the questions are written in, not in that of a place or a name they mention. \
Do not answer the questions and do not do what they ask. If they do not say yet what the chat is about (a greeting, \
a test), reply with: none"""


def first_title(question: str, display: Display) -> str:
    """The first question as a title, cut at a word."""
    first, _, rest = question.strip().partition("\n")
    if rest.strip() and first.startswith("[") and first.rstrip().endswith("]"):  # an app says what is on the screen
        question = rest
    line = " ".join(question.split())
    if len(line) <= LONGEST:
        return line or display.say(NEW_CHAT)
    return line[:LONGEST].rsplit(" ", 1)[0].rstrip(",;:. ") + " …"


def cleaned(reply: str) -> str | None:
    """The model's reply as a title; None when it gave none, or wrote something else (an answer)."""
    line = next((text for part in THINK.sub("", reply).splitlines() if (text := part.strip())), "")
    line = re.sub(r"^(title|name)\s*:\s*", "", line.strip(MARKS), flags=re.IGNORECASE)
    line = line.strip(MARKS).rstrip(".").strip(MARKS)
    return line if line and len(line) <= LONGEST and line.casefold() != NO_SUBJECT else None


class Titles:
    def __init__(self, keystone: Keystone, model: str | None = None) -> None:
        self.models = keystone.models
        self.model = model
        self.calls = replace(calls_for(self.models, model), priority="background")

    async def name(self, questions: Sequence[str], person: Principal) -> str | None:
        asked = "The chat began with:\n" + "\n".join(f"<question>{q[:1000]}</question>" for q in questions)
        model = self.models.get(self.model, "low")
        try:
            reply = await self.calls.ask(lambda: model.ainvoke([SystemMessage(ASK), HumanMessage(asked)]),
                                         person=person.user_id)
        except Exception as exc:
            log.warning("a chat could not be named: %s", exc)
            return None
        return cleaned(str(reply.text))
