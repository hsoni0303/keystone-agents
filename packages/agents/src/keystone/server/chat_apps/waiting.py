"""What a chat waits for, as it is asked in a chat app and answered there: a question by a button or in words, an action
by a button only. A password or a code is neither asked nor taken there: what is written in a chat stays in it."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

from keystone.chat_apps import ChatAppsConfig, Choice
from keystone.core.principal import public_thread
from keystone.core.question import actions_of
from keystone.server.chat_state import public_chat

if TYPE_CHECKING:
    from keystone.agents import Keystone

LONGEST_DATA = 64
LONGEST_BUTTON = 40
"""An option longer than this stands in the text, and its button has its number."""


class Waits:
    """One thing a chat waits for."""

    def __init__(self, thread: str, waiting: dict[str, Any], config: ChatAppsConfig) -> None:
        value = waiting["value"]
        about: dict[str, Any] = value if isinstance(value, dict) else {"question": str(value)}
        self.id, self.words = waiting["id"], config.words
        self.key = hashlib.sha256(f"{thread} {self.id}".encode()).hexdigest()[:16]
        """What a button knows of the question it answers, beside its chat: the person may be in another by then."""
        self.chat = public_thread(thread)
        self.actions = actions_of(value)
        self.elsewhere = bool(self.actions) and not config.approvals
        self.question = str(about.get("question") or json.dumps(about, ensure_ascii=False, default=str))
        self.options = [str(option) for option in about.get("options") or []]
        secret = about.get("secret")
        self.secret = self.words.secret.format(site=secret["site"]) if secret else None

    def shown(self) -> tuple[str, list[Choice]]:
        """How it is asked: the text, and the buttons under it."""
        if self.elsewhere:
            return self.words.waits_elsewhere, []
        text, buttons = self._approval() if self.actions else self._question()
        return text, [Choice(says, self._data(chosen)) for chosen, says in buttons.items()]

    def _data(self, chosen: str) -> str:
        short = f"w:{self.key}:{chosen}"
        return whole if len((whole := f"{short}:{self.chat}").encode()) <= LONGEST_DATA else short

    def pressed(self, chosen: str) -> tuple[Any, str]:
        """The answer a button gives, and what is said to it. None: it gives none."""
        if self.elsewhere:
            return None, self.words.waits_elsewhere
        answers = {"1": (self._decided(type="approve"), self.words.approved),
                   "0": (self._decided(type="reject"), self.words.refused)} if self.actions else {
                       str(n): (option, option) for n, option in enumerate(self.options)}
        return answers.get(chosen, (None, self.words.answered_already))

    def written(self, text: str) -> tuple[Any, str]:
        """The answer that words give: to an action, that it should not be done so. None: they give none, and what is
        said to them."""
        if self.elsewhere:
            return None, self.words.waits_elsewhere
        if self.secret:
            return None, self.secret
        return (self._decided(type="reject", message=text) if self.actions else text), ""

    def _decided(self, **decision: str) -> dict[str, Any]:
        return {"decisions": [decision] * len(self.actions)}

    def _approval(self) -> tuple[str, dict[str, str]]:
        words, count = self.words, len(self.actions)
        shown = [str(a.get("description") or f"{a['name']}\n\n```json\n{json.dumps(a.get('args'), default=str)}\n```")
                 for a in self.actions]
        yes, no = (words.approve, words.refuse) if count == 1 else (
            words.approve_all.format(count=count), words.refuse_all)
        return "\n\n".join([*shown, words.waits_for_yes]), {"1": yes, "0": no}

    def _question(self) -> tuple[str, dict[str, str]]:
        text = self.secret or self.question
        if all(len(option) <= LONGEST_BUTTON for option in self.options):
            return text, {str(n): option for n, option in enumerate(self.options)}
        listed = "\n".join(f"{n}. {option}" for n, option in enumerate(self.options, start=1))
        return f"{text}\n\n{listed}", {str(n): str(n + 1) for n in range(len(self.options))}


async def waiting_in(keystone: Keystone, agent: str, thread: str, config: ChatAppsConfig) -> list[Waits]:
    """All that a stored chat waits for. It is asked one by one: the next once the first is answered."""
    return [Waits(thread, waiting, config) for waiting in (await public_chat(keystone, agent, thread))["waiting"]]
