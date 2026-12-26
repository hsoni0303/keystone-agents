"""A stored chat as its person sees it, and what a request asks of it: a question, or an answer to what it waits for."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ag_ui.core import AssistantMessage, RunAgentInput, UserMessage
from langchain_core.messages import HumanMessage
from langgraph.constants import END

from keystone.agents.phases import CALL, PROBLEM, STATUS, label_of
from keystone.channels import HAND_ON_TO, HANDED_ON
from keystone.core.answers import answer_id
from keystone.core.principal import Principal, thread_key
from keystone.core.results import Result
from keystone.core.specs import AgentSpec
from keystone.core.state import RESULTS, TURNS, asks
from keystone.server.errors import Refused

if TYPE_CHECKING:
    from keystone.agents import Keystone


AT = "at"
"""When a question came, kept with its message. It is sent to no model."""


def chat_messages(state: Mapping[str, Any]) -> list[Any]:
    """A chat's state as the person sees it: their questions (with their own ids) and each checked answer, each
    with its time (`at`), where that is known."""
    out: list[Any] = []
    remaining: list[dict[str, Any]] = list(state.get(TURNS) or [])
    for message in state.get("messages") or []:
        if not (isinstance(message, HumanMessage) and asks(message)):
            continue
        at = message.additional_kwargs.get(AT)
        out.append(UserMessage(id=str(message.id), role="user", content=str(message.content), name=message.name, at=at))
        turn = next((t for t in remaining if t.get("question") == message.content), None)
        if turn is not None and turn.get("text"):
            remaining.remove(turn)
            out.append(AssistantMessage(id=answer_id(str(message.id)), role="assistant", content=str(turn["text"]),
                                        name=turn.get("by"), at=turn.get("at")))
    return out


def sent_meanwhile(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the person sent to the agents while they worked on a question, by the id of that question."""
    return [{"question": turn.get("id"), **sent} for turn in state.get(TURNS) or [] for sent in turn.get("sent") or ()]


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


def depth_asked(input: RunAgentInput) -> str | None:
    """`forwardedProps.depth`: the step of the project's `depth:` that the question is worked on at."""
    asked = input.forwarded_props.get("depth") if isinstance(input.forwarded_props, dict) else None
    return str(asked) if asked is not None else None


def handed_to(spec: AgentSpec, input: RunAgentInput) -> str | None:
    """`forwardedProps.hand_on_to`: who is to answer in the place of the agent that is asked."""
    asked = input.forwarded_props.get(HAND_ON_TO) if isinstance(input.forwarded_props, dict) else None
    if asked is not None and asked not in spec.hands_on_to:
        raise Refused(422, "agent.not_handed_to", f"{spec.name} hands no question on to '{asked}'")
    return asked


def was_handed_on(request: Mapping[str, Any]) -> bool:
    """Whether a run's agent answered in the place of the one the person asked."""
    return (request.get("forwardedProps") or {}).get(HANDED_ON) is True


def goes_ahead(input: RunAgentInput) -> bool:
    """`forwardedProps.go_ahead`: a research of this run begins without showing its questions first."""
    return isinstance(input.forwarded_props, dict) and input.forwarded_props.get("go_ahead") is True


async def public_chat(keystone: Keystone, agent: str | None, thread: str) -> dict[str, Any]:
    """A stored chat as its person sees it: its messages, and what it waits for them to answer."""
    snapshot = await (await keystone.graph_of(thread, agent)).aget_state({"configurable": {"thread_id": thread}})
    return {"messages": chat_messages(snapshot.values or {}), "sent_meanwhile": sent_meanwhile(snapshot.values or {}),
            "waiting": [{"id": waits.id, "value": waits.value} for waits in snapshot.interrupts]}


async def workflows_of(keystone: Keystone, agent: str | None, thread: str) -> list[dict[str, Any]]:
    """What the lead of a chat had done piece by piece: each phase with its pieces, the oldest first."""
    state = await (await keystone.graph_of(thread, agent)).aget_state({"configurable": {"thread_id": thread}})
    found = []
    for id, held in ((state.values or {}).get(RESULTS) or {}).items():
        result = Result.model_validate(held)
        if result.kind != "phase" or "phase" not in result.args:
            continue
        rows = result.value["rows"]
        found.append({"result": id, "at": result.measured_at, **{k: result.args.get(k) for k in (
            "title", "phase", "member", "need")}, "pieces": [
                {"nr": nr, "label": label_of(row), "call_id": row.get(CALL), "status": row.get(STATUS),
                 "problem": row.get(PROBLEM)} for nr, row in enumerate(rows, 1)]})
    return found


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
