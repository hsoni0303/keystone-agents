"""The lasting chats: `GET /assistant`, the one agent with `role: assistant` as its person has it, which begins anew
after `DELETE /assistant`, and the one chat of each agent they made. What was told there by itself, as news of standing
agents, stands in it at its time."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from keystone.core.errors import NotFoundError
from keystone.core.principal import Principal, thread_key
from keystone.core.standing import News
from keystone.server.chat_state import public_chat
from keystone.server.chats import Chats
from keystone.server.config import served_agents
from keystone.server.threads import Chat as Caller
from keystone.standing.looking_around import look_around

if TYPE_CHECKING:
    from keystone.agents import Keystone


def assistant_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> None:
    def named() -> str:
        for name in served_agents(keystone, app.state.config):
            if keystone.agent(name).role == "assistant":
                return name
        raise NotFoundError("no agent has `role: assistant`")

    @app.delete("/assistant")
    async def anew(person: Caller) -> dict[str, int]:
        """Nothing of it is left, as if they had never met: its chat, the chats it opened to work in, the jobs that are
        no agent's of theirs, the files it wrote there and what is remembered of them. Their agents, other chats, notes
        and own files stay. How many of each went."""
        return await _forgotten(keystone, chats, person, named())

    @app.get("/assistant")
    async def assistant(person: Caller, timezone: str | None = None) -> dict[str, Any]:
        """Whom it is, its chat, and all that was said there with the last of its news, the oldest first. `timezone`:
        the person's, for what it does by itself (`standing.looks_around`)."""
        name = named()
        standing = keystone.services["standing"]
        if standing.config.looks_around and await chats.begin(person, name, keystone.label(name)):
            await look_around(standing, person, name, timezone)
        return await lasting(keystone, chats, person, name, name, await standing.news(person)) | {
            "label": keystone.label(name)}


async def _forgotten(keystone: Keystone, chats: Chats, person: Principal, name: str) -> dict[str, int]:
    services, main = keystone.services, thread_key(person, await chats.lasting(person, name))
    standing, own, channels = services["standing"], services.get("own_agents"), services.get("channels")
    theirs = {job.id for job in await own.jobs(person)} if own else set()
    jobs = [job for job in await standing.every(person) if job.id not in theirs]
    for job in jobs:  # first, so that none begins to work meanwhile
        await standing.remove(person, job.id)
    asked = [main, *(thread_key(person, job.chat) for job in jobs)]
    placed = await (await channels.store()).chats(person.hashed_id(), by_agent=True) if channels else []
    gone = {main, *asked, *(p.thread for p in placed if p.asked_in in asked)}
    there = [chat for chat in [await chats.store.get(thread) for thread in gone] if chat is not None]
    folder = services.get("folder")
    files = [k for k in await folder.list(person) if k.by is not None and k.thread in gone] if folder else []
    for kept in files:
        await services["folder"].delete(person, kept.path)
    for chat in there:
        await chats.delete(person, chat.id)
    if keystone.memory and keystone.memory.knows(person):
        await keystone.memory.clear(person, everywhere=False)
    return {"chats": len(there), "jobs": len(jobs), "files": len(files)}


async def lasting(keystone: Keystone, chats: Chats, person: Principal, agent: str, name: str, news: list[News]
                  ) -> dict[str, Any]:
    """The one chat of that name, though nothing was said there yet, with these news in it."""
    thread_id = await chats.lasting(person, name)
    thread = thread_key(person, thread_id)
    begun = await chats.store.get(thread) is not None
    chat = await public_chat(keystone, agent, thread) if begun else {
        "messages": [], "sent_meanwhile": [], "waiting": []}
    running = await chats.runs.running(thread)
    told = [{"id": f"news-{n.id}", "role": "assistant", "content": n.text, "at": n.at.isoformat(),
             "news": {"id": n.id, "standing": n.agent, "name": n.name, "kind": n.kind, "thread_id": n.chat,
                      "seen": n.seen_at is not None}} for n in news]
    return chat | {"agent": agent, "thread_id": thread_id, "running": running.key[1] if running else None,
                   "messages": _in_order([m.model_dump(mode="json", exclude_none=True) for m in chat["messages"]],
                                         told)}


def _in_order(said: list[dict[str, Any]], news: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Both as one list. What was said keeps its order: a message without a time goes with the one before it."""
    out, left = [], sorted(news, key=lambda n: n["at"])
    for message in said:
        while left and message["role"] == "user" and message.get("at") and left[0]["at"] < message["at"]:
            out.append(left.pop(0))
        out.append(message)
    return [*out, *left]
