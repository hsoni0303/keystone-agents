"""How the server starts a run: for a request, for a question whose turn in the queue came, and for a run whose server
is gone."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from ag_ui.core import BaseEvent, ResumeEntry, RunAgentInput, UserMessage

from keystone.agents.unattended import from_client
from keystone.channels import HANDED_ON
from keystone.core.principal import Principal, kept_person, thread_key
from keystone.core.state import BY_AGENT
from keystone.server.agui import KeystoneAGUIAgent, asked_by_agent
from keystone.server.auth import AuthProvider, person_again
from keystone.server.messages import Messages, without_messages
from keystone.server.queue import Queued
from keystone.server.run import Run
from keystone.server.runs import RunRegistry
from keystone.storage import RunRecord

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.server.chats import Chats


def own_question(of: str, content: Any = "", name: str | None = None) -> UserMessage:
    """The question of a run the server starts itself. `of`: the id of what it is for, which gives it its own."""
    return UserMessage(id=f"{of}-q", role="user", content=content, name=name)


def run_input(thread_id: str, run_id: str, *messages: UserMessage, props: dict[str, Any] | None = None,
              resume: list[ResumeEntry] | None = None) -> RunAgentInput:
    """What a client would send to start a run, for one the server starts itself."""
    return RunAgentInput(thread_id=thread_id, run_id=run_id, state={}, tools=[], context=[],
                         forwarded_props=props or {}, messages=list(messages), resume=resume)


class Starts:
    def __init__(self, keystone: Keystone, runs: RunRegistry, provider: AuthProvider, *, interrupt_outcome: bool
                 ) -> None:
        self.keystone = keystone
        self.runs = runs
        self.provider = provider
        self.interrupt_outcome = interrupt_outcome
        self.chats: Chats
        """The list of chats (it needs the queue, which needs these starts)."""
        self.answers: Callable[[Principal, RunAgentInput], Awaitable[RunAgentInput]] | None = None
        """Told of each request before it starts: an answer to a standing agent goes on as its run."""

        self.messages: Messages | None = None
        """What agents write to each other, where a person can make some."""

    async def _agent(self, name: str, principal: Principal) -> KeystoneAGUIAgent:
        await self.keystone.prepare()
        return KeystoneAGUIAgent(keystone=self.keystone, agent=name, principal=principal,
                                 description=self.keystone.agent(name).description,
                                 interrupt_outcome=self.interrupt_outcome)

    async def asked(self, name: str, principal: Principal, asked: RunAgentInput, *, limited: bool = True,
                    ours: bool = False) -> Run:
        """`limited`: refused when the person has as many going as they may; else it only counts for the others.
        `ours`: this server wrote the request."""
        if limited and not ours:
            asked = asked.model_copy(update={"forwarded_props": without_messages(from_client(asked.forwarded_props))})
        asked = await self.answers(principal, asked) if self.answers is not None else asked
        asked = await self.messages.along(principal, asked) if self.messages is not None else asked
        chat = await self.chats.open(name, principal, asked)
        agent = await self._agent(name, principal)
        agent.incognito = chat.incognito
        run = await self.runs.start((thread_key(principal, asked.thread_id), asked.run_id), agent.run(asked),
                                    agent=name, leaving=agent.leaving, hand_over=agent.hand_over,
                                    person=kept_person(principal), request=_kept(asked), limited=limited,
                                    by_agent=asked_by_agent(asked))
        self._tied(agent, run)
        await self.chats.begun(chat, principal, asked, run)
        return run

    async def queued(self, item: Queued, principal: Principal) -> Run:
        return await self.asked(item.agent, principal, run_input(
            item.thread_id, item.run_id,
            UserMessage(id=item.instead, role="user", content=item.text) if item.instead else
            own_question(item.id, item.text, BY_AGENT if item.by_agent else None),
            props=({"incognito": True} if item.incognito else {}) | ({"depth": item.depth} if item.depth else {})
            | ({HANDED_ON: True} if item.instead else {}) | item.props), ours=True)

    async def again(self, record: RunRecord, before: list[BaseEvent]) -> Run | None:
        """Go on with a run after these events; None when its person must sign in first."""
        principal = await self.person(record.person)
        if principal is None:
            return None
        agent = await self._agent(record.agent, principal)
        chat = await self.chats.store.get(record.key[0])
        agent.incognito = chat is not None and chat.incognito
        run = await self.runs.start(record.key, agent.carry_on(RunAgentInput.model_validate(record.request), before),
                                    agent=record.agent, leaving=agent.leaving, hand_over=agent.hand_over,
                                    before=before, person=record.person, request=record.request)
        self._tied(agent, run)
        return run

    def _tied(self, agent: KeystoneAGUIAgent, run: Run) -> None:
        agent.gone = lambda: run.handed_over
        agent.ours = lambda: self.runs.still_ours(run)

    async def person(self, kept: dict[str, Any]) -> Principal | None:
        return await person_again(self.provider, kept)


def _kept(asked: RunAgentInput) -> dict[str, Any]:
    """What another server needs of a request to go on with its run: the chat's answers are in the chat already."""
    mine = asked.model_copy(update={"messages": [m for m in asked.messages if isinstance(m, UserMessage)]})
    kept: dict[str, Any] = mine.model_dump(mode="json", by_alias=True, exclude_none=True)
    return kept
