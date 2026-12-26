"""`GET /assistant`: the one agent with `role: assistant` as its person has it. They have one lasting chat with it, and
what it told them by itself, as news of standing agents, stands in it at its time."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from keystone.core.errors import NotFoundError
from keystone.core.principal import Principal, thread_key
from keystone.server.chat_state import public_chat
from keystone.server.chats import Chats
from keystone.server.config import served_agents
from keystone.server.threads import Chat as Caller

if TYPE_CHECKING:
    from keystone.agents import Keystone


def assistant_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    async def lasting(person: Principal, agent: str) -> str:
        """The id of the chat: a deleted one can't be opened again, so the next has a number."""
        id, number = agent, 1
        while await chats.store.deleted(thread_key(person, id)):
            id, number = f"{agent}-{number + 1}", number + 1
        return id

    @app.get("/assistant")
    async def assistant(person: Caller) -> dict[str, Any]:
        """Whom it is, its chat, and all that was said there with the last of its news, the oldest first."""
        name = next((n for n in served_agents(keystone, app.state.config) if keystone.agent(n).role == "assistant"),
                    None)
        if name is None:
            raise NotFoundError("no agent has `role: assistant`")
        thread_id = await lasting(person, name)
        thread = thread_key(person, thread_id)
        begun = await chats.store.get(thread) is not None
        chat = await public_chat(keystone, name, thread) if begun else {
            "messages": [], "sent_meanwhile": [], "waiting": []}
        running = await chats.runs.running(thread)
        news = [{"id": f"news-{n.id}", "role": "assistant", "content": n.text, "at": n.at.isoformat(),
                 "news": {"id": n.id, "standing": n.agent, "name": n.name, "kind": n.kind, "thread_id": n.chat,
                          "seen": n.seen_at is not None}}
                for n in await keystone.services["standing"].news(person)]
        return chat | {"agent": name, "label": keystone.label(name), "thread_id": thread_id,
                       "running": running.key[1] if running else None,
                       "messages": _in_order([m.model_dump(mode="json", exclude_none=True) for m in chat["messages"]],
                                             news)}


def _in_order(said: list[dict[str, Any]], news: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Both as one list. What was said keeps its order: a message without a time goes with the one before it."""
    out, left = [], sorted(news, key=lambda n: n["at"])
    for message in said:
        while left and message["role"] == "user" and message.get("at") and left[0]["at"] < message["at"]:
            out.append(left.pop(0))
        out.append(message)
    return [*out, *left]
