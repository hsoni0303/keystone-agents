"""Finding one's own chats by what was said in them (`server.search_chats`): `GET /threads?search=`. What was said is
kept with the list of chats as each question ends; a chat from before is taken in when its person first searches."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from keystone.core.answers import answer_id
from keystone.core.finding import shown_in, words_in
from keystone.core.principal import Principal
from keystone.server.chats import Chats
from keystone.server.errors import Refused
from keystone.server.run import Run
from keystone.storage import Chat
from keystone.storage.chats import Exchange

log = logging.getLogger("keystone.server")
TAKEN_IN = 200
"""Chats from before that one search takes in, the last used first; the next takes the next ones."""


class Search:
    def __init__(self, chats: Chats, *, keep: bool) -> None:
        """`keep`: what is said from now on."""
        self.chats = chats
        if keep:
            chats.runs.on_done.append(self._ended)

    async def _ended(self, run: Run) -> None:
        try:
            chat = await self.chats.store.get(run.key[0])
            if chat is not None and not chat.incognito:
                await self._take_in(chat)
        except Exception:  # the next question in the chat, or a search, makes up for it
            log.exception("what was said in a chat could not be kept for searching")

    async def _take_in(self, chat: Chat) -> None:
        said = [Exchange(str(t["id"]), t["question"], t["text"],
                         datetime.fromisoformat(t["at"]) if t.get("at") else chat.updated_at)
                for t in await self.chats.keystone.turns(chat.thread) if t.get("text")]
        await self.chats.store.say(chat.thread, said)

    async def find(self, person: Principal, asked: str, limit: int) -> list[dict[str, Any]]:
        """The person's chats that have all these words in their title, or in one question with its answer: those with
        the title first, then what was said last."""
        wanted, store = words_in(asked), self.chats.store
        if not wanted:
            raise Refused(422, "search.no_words", "there is no word to look for")
        for chat in await store.unsearched(person.hashed_id(), TAKEN_IN):
            await self._take_in(chat)
        found = await store.search(person.hashed_id(), wanted, limit)
        summaries = await self.chats.summaries([chat for chat, _ in found])
        return [s.model_dump(mode="json") | {"found": _shown(said, wanted) if said else None}
                for s, (_, said) in zip(summaries, found, strict=True)]


def _shown(said: Exchange, wanted: list[str]) -> dict[str, Any]:
    """Where in the chat it is, and the words around it."""
    in_answer = shown_in(said.answer, wanted)
    return {"message_id": answer_id(said.id) if in_answer else said.id, "at": said.at.isoformat(),
            "pieces": in_answer or shown_in(said.question, wanted)}
