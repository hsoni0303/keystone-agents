"""A stored chat as its person sees it, and what a request asks of it: a question, or an answer to what it waits for."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ag_ui.core import AssistantMessage, RunAgentInput, UserMessage
from langchain_core.messages import HumanMessage
from langgraph.constants import END

from keystone.core.answers import answer_id
from keystone.core.principal import Principal, thread_key
from keystone.core.state import TURNS, asks

if TYPE_CHECKING:
    from keystone.agents import Keystone


def chat_messages(state: Mapping[str, Any]) -> list[Any]:
    """A chat's state as the person sees it: their questions (with their own ids) and each checked answer."""
    out: list[Any] = []
    remaining: list[dict[str, Any]] = list(state.get(TURNS) or [])
    for message in state.get("messages") or []:
        if not (isinstance(message, HumanMessage) and asks(message)):
            continue
        out.append(UserMessage(id=str(message.id), role="user", content=str(message.content), name=message.name))
        turn = next((t for t in remaining if t.get("question") == message.content), None)
        if turn is not None and turn.get("text"):
            remaining.remove(turn)
            out.append(AssistantMessage(id=answer_id(str(message.id)), role="assistant", content=str(turn["text"])))
    return out


def newest_question(input: RunAgentInput) -> UserMessage | None:
    """What the person asks with it: the last message that is theirs."""
    return next((m for m in reversed(input.messages) if isinstance(m, UserMessage)), None)


def resume_answers(input: RunAgentInput) -> list[Any]:
    """The person's answers that resume a paused run, from either resume form; empty when the run is not a resume."""
    if input.resume:
        return [entry.payload for entry in input.resume]
    command = (input.forwarded_props or {}).get("command") if isinstance(input.forwarded_props, dict) else None
    answer = command.get("resume") if isinstance(command, dict) else None
    return [] if answer is None else [answer]


def asks_incognito(input: RunAgentInput) -> bool:
    """`forwardedProps.incognito`: nothing remembered is read in this chat from now on, nor anything of it kept."""
    return isinstance(input.forwarded_props, dict) and input.forwarded_props.get("incognito") is True


async def public_chat(keystone: Keystone, agent: str | None, thread: str) -> dict[str, Any]:
    """A stored chat as its person sees it: its messages, and what it waits for them to answer."""
    snapshot = await (await keystone.graph_of(thread, agent)).aget_state({"configurable": {"thread_id": thread}})
    return {"messages": chat_messages(snapshot.values or {}),
            "waiting": [{"id": waits.id, "value": waits.value} for waits in snapshot.interrupts]}


async def stop_waiting(keystone: Keystone, agent: str, thread: str) -> None:
    """Nobody will answer what a stored chat waits with: its next question starts anew."""
    await keystone.compile(agent).aupdate_state({"configurable": {"thread_id": thread}}, None, as_node=END)


async def still_waits(keystone: Keystone, agent: str, principal: Principal, input: RunAgentInput) -> bool:
    """Whether a resume answers something that still waits (one answered in another tab, or twice, doesn't). True for
    a question, which waits for nothing."""
    if not resume_answers(input):
        return True
    thread = thread_key(principal, input.thread_id)
    graph = await keystone.graph_of(thread, agent)
    return waits_for(input, await graph.aget_state({"configurable": {"thread_id": thread}}))


def waits_for(input: RunAgentInput, snapshot: Any) -> bool:
    waiting = {i.id for i in snapshot.interrupts}
    asked = {entry.interrupt_id for entry in input.resume or []}
    return bool(waiting) and asked <= waiting
