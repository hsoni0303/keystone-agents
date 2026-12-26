"""What the agents of a person write to each other (`keystone.own_agents.messages`), brought from chat to chat by this
server, and the turns in a group chat: when one has answered, the next is asked."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from ag_ui.core import RunAgentInput

from keystone.agents.unattended import NOTHING_TO_TELL, Unattended
from keystone.channels.following import answer_in
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.own_agents import OwnAgents
from keystone.own_agents.messages import (
    FAILED,
    FROM,
    MESSAGE,
    TURN,
    AgentMessage,
    Reached,
    answered,
    as_props,
    message_of,
)
from keystone.server.chat_state import newest_question, resume_answers
from keystone.server.chats import Chats
from keystone.server.run import Run
from keystone.standing.running import held_in

if TYPE_CHECKING:
    from keystone.agents import Keystone

CARRIED = (MESSAGE, "keystone")
"""What a run that goes on with the person's answer keeps of the request that began it."""


class Messages:
    def __init__(self, keystone: Keystone, chats: Chats, book: OwnAgents) -> None:
        self.keystone, self.chats, self.book = keystone, chats, book
        book.post = self.send
        chats.runs.on_done.append(self._ended)

    async def send(self, person: Principal, to: Reached, message: AgentMessage, *, id: str) -> None:
        chat = await self.chats.lasting(person, to.chat)
        if to.own is not None:
            await self.book.belongs(person, chat, to.own)
            if turn := await self.book.speak(person, chat, message.text):
                message = message.model_copy(update={"turn": turn, "left": message.left // len(turn)})
        await self._bring(person, chat, to.name, to.agent, message, id=id)

    async def _bring(self, person: Principal, chat: str, title: str, agent: str, message: AgentMessage, *, id: str
                     ) -> None:
        say = self.keystone.display.say
        text = say(FROM, name=message.by, text=message.text) if message.by else message.text
        alone = Unattended(since=utcnow(), asks=True).as_props() if message.alone else {}
        await self.chats.ask_there(person, chat, title, agent, text, props=as_props(message) | alone, id=id)

    async def along(self, person: Principal, asked: RunAgentInput) -> RunAgentInput:
        """A request with what it goes on from: an answer of the person with the message that was being worked on, a
        question in a group with who answers it."""
        thread, props = thread_key(person, asked.thread_id), dict(asked.forwarded_props or {})
        if resume_answers(asked):
            before = await self.chats.runs.latest(thread)
            kept = (before.request.get("forwardedProps") or {}) if before is not None else {}
            props |= {name: kept[name] for name in CARRIED if message_of(kept) is not None and name in kept}
        elif (MESSAGE not in props and (question := newest_question(asked)) is not None
                and (turn := await self.book.speak(person, asked.thread_id, str(question.content)))):
            props |= as_props(AgentMessage(by="", text="", turn=turn, left=self.book.config.messages // len(turn)))
        return asked.model_copy(update={"forwarded_props": props})

    async def _ended(self, run: Run) -> None:
        message = message_of(run.request.get("forwardedProps"))
        if message is None or run.outcome == "waiting" or not (message.turn or message.back):
            return
        if (person := await self.chats.queues.again(run.person)) is None:
            return
        thread, id = run.key[0], uuid.uuid5(uuid.NAMESPACE_OID, f"{run.key[1]} ended").hex[:12]
        there: RunContext | None = None
        final: dict[str, Any] = {}
        if run.outcome == "finished":
            there, final = await held_in(self.keystone, run.agent, person, thread)
        said = answered(message, await self._name(person, run, message), there, final,
                        instead="" if there is not None else FAILED)
        if message.turn[1:]:
            if there is None or answer_in(final).strip() == NOTHING_TO_TELL:
                said = message
            said = said.model_copy(update={"turn": message.turn[1:], "back": message.back, "left": message.left,
                                           "answers": False, "alone": message.alone})
            await self._next(person, public_thread(thread), run, said, id)
        elif message.back is not None:
            back = message.back
            await self._bring(person, back.thread_id, back.title, back.agent, said, id=id)

    async def _next(self, person: Principal, chat: str, run: Run, said: AgentMessage, id: str) -> None:
        names = {a.id: a.name for a in await self.book.all(person)}
        if said.turn[0] in names:
            text = self.keystone.display.say(TURN, name=names[said.turn[0]])
            alone = Unattended(since=utcnow(), asks=True).as_props() if said.alone else {}
            await self.chats.ask_there(person, chat, "", run.agent, text, props=as_props(said) | alone, id=id)

    async def _name(self, person: Principal, run: Run, message: AgentMessage) -> str:
        """Who has answered."""
        chat = public_thread(run.key[0])
        id = message.turn[0] if message.turn else (await self.book.whose(person, [chat])).get(chat)
        names: dict[str, str] = {a.id: a.name for a in await self.book.all(person)}
        return names.get(id or "") or self.keystone.label(run.agent)


def without_messages(props: Any) -> Any:
    """What a client sent, without what only this server may say."""
    return {k: v for k, v in props.items() if k != MESSAGE} if isinstance(props, dict) else props
