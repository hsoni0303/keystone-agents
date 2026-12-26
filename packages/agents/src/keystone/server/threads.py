"""What a person can do with one thread: follow its run, stop it, send it a message, and keep questions waiting."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any

from ag_ui.encoder import EventEncoder
from fastapi import Depends, FastAPI, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from keystone.core.depth import depth_named
from keystone.core.principal import Principal, thread_key
from keystone.server.capabilities import CHAT, STEERING, requires
from keystone.server.config import ServerConfig, one_of
from keystone.server.errors import Refused, checked_text
from keystone.server.queue import Queues
from keystone.server.reaching import Reach
from keystone.server.run import KEEPALIVE, Run, last_event_id
from keystone.server.runs import RunRegistry
from keystone.storage import RunRecord

Chat = Annotated[Principal, Depends(requires(CHAT))]
Steer = Annotated[Principal, Depends(requires(STEERING))]


class SteerRequest(BaseModel):
    text: str
    call_id: str | None = None


class QueueRequest(BaseModel):
    text: str
    agent: str | None = None
    depth: str | None = None


class QueueEdit(BaseModel):
    text: str | None = None
    position: int | None = None


class PauseRequest(BaseModel):
    paused: bool = True


def stream(runs: RunRegistry, run: Run | RunRecord, request: Request, after: int = 0) -> StreamingResponse:
    """The run's events from number `after` on as server-sent events, each with its number as the SSE id."""
    encoder = EventEncoder(accept=request.headers.get("accept") or "text/event-stream")

    async def lines() -> AsyncIterator[str]:
        async for item in runs.follow(run, after):
            yield ": keepalive\n\n" if item is KEEPALIVE else f"id: {item[0]}\n{encoder.encode(item[1])}"

    return StreamingResponse(lines(), media_type=encoder.get_content_type())


def thread_routes(app: FastAPI, reach: Reach, runs: RunRegistry, queues: Queues, config: ServerConfig) -> None:
    """A thread's running question: re-attach to it, cancel it, steer it."""

    @app.get("/threads/{thread_id}/runs/{run_id}/stream")
    async def reattach(thread_id: str, run_id: str, request: Request, principal: Chat) -> StreamingResponse:
        key = thread_key(principal, thread_id), run_id
        await queues.begins(*key)
        found = await runs.get(key)
        if found is None:
            raise Refused(404, "run.not_found", f"no run '{run_id}' on thread '{thread_id}'")
        after = last_event_id(request.headers.get("last-event-id"), request.query_params.get("after"))
        return stream(runs, found, request, after)

    @app.post("/threads/{thread_id}/runs/{run_id}/cancel")
    async def cancel(thread_id: str, run_id: str, principal: Chat) -> dict[str, bool]:
        return {"cancelled": await reach.cancel((thread_key(principal, thread_id), run_id))}

    @app.post("/threads/{thread_id}/steer")
    async def steer(thread_id: str, body: SteerRequest, principal: Steer) -> dict[str, bool]:
        text = checked_text(body.text, config.max_question_chars)
        return {"delivered": await reach.steer(thread_key(principal, thread_id), text, body.call_id)}

    @app.post("/threads/{thread_id}/answer-now")
    async def answer_now(thread_id: str, principal: Steer) -> dict[str, bool]:
        return {"delivered": await reach.answer_now(thread_key(principal, thread_id))}

    @app.post("/threads/{thread_id}/calls/{call_id}/stop")
    async def stop_call(thread_id: str, call_id: str, principal: Steer) -> dict[str, bool]:
        """Stop one member's work, or one piece of a workflow; the others go on."""
        return {"stopped": await reach.stop_call(thread_key(principal, thread_id), call_id)}


def queue_routes(app: FastAPI, reach: Reach, queues: Queues, config: ServerConfig, served: list[str]) -> None:
    """The thread's queue: what waits for the running question to end, and messages nobody read."""

    @app.get("/threads/{thread_id}/queue")
    async def queued(thread_id: str, principal: Chat) -> dict[str, Any]:
        return await queues.view(thread_key(principal, thread_id))

    @app.post("/threads/{thread_id}/queue")
    async def enqueue(thread_id: str, body: QueueRequest, principal: Chat) -> dict[str, Any]:
        agent = one_of(served, body.agent)
        thread = thread_key(principal, thread_id)
        depth_named(app.state.keystone.builder.depths, body.depth)
        item, place = await queues.add(thread, checked_text(body.text, config.max_question_chars), agent=agent,
                                       thread_id=thread_id, principal=principal, depth=body.depth)
        return item.public(place) | {"started": place == 0}

    @app.patch("/threads/{thread_id}/queue/{item_id}")
    async def edit(thread_id: str, item_id: str, body: QueueEdit, principal: Chat) -> dict[str, Any]:
        thread = thread_key(principal, thread_id)
        text = None if body.text is None else checked_text(body.text, config.max_question_chars)
        await queues.edit(thread, item_id, text=text, position=body.position)
        return await queues.view(thread)

    @app.delete("/threads/{thread_id}/queue/{item_id}")
    async def remove(thread_id: str, item_id: str, principal: Chat) -> dict[str, Any]:
        thread = thread_key(principal, thread_id)
        await queues.remove(thread, item_id)
        return await queues.view(thread)

    @app.post("/threads/{thread_id}/queue/{item_id}/run")
    async def run_now(thread_id: str, item_id: str, principal: Chat) -> dict[str, str]:
        run = await queues.run_now(thread_key(principal, thread_id), item_id, principal=principal)
        return {"run_id": run.key[1]}

    @app.post("/threads/{thread_id}/queue/{item_id}/steer")
    async def send_to_run(thread_id: str, item_id: str, principal: Steer) -> dict[str, bool]:
        thread = thread_key(principal, thread_id)
        return {"delivered": await queues.take(thread, item_id, lambda item: reach.steer(
            thread, item.text, by_agent=item.by_agent))}

    @app.delete("/threads/{thread_id}/queue")
    async def clear(thread_id: str, principal: Chat) -> dict[str, int]:
        return {"cleared": await queues.clear(thread_key(principal, thread_id))}

    @app.post("/threads/{thread_id}/queue/pause")
    async def pause(thread_id: str, principal: Chat, body: PauseRequest | None = None) -> dict[str, Any]:
        thread = thread_key(principal, thread_id)
        await queues.pause(thread, body is None or body.paused, principal=principal)
        return await queues.view(thread)

    @app.post("/threads/{thread_id}/unread/{letter_id}/ask")
    async def ask_unread(thread_id: str, letter_id: str, principal: Chat) -> dict[str, Any]:
        thread = thread_key(principal, thread_id)
        item, place = await queues.ask_unread(thread, letter_id, thread_id=thread_id, principal=principal)
        return item.public(place) | {"started": place == 0}

    @app.delete("/threads/{thread_id}/unread/{letter_id}")
    async def drop_unread(thread_id: str, letter_id: str, principal: Chat) -> dict[str, Any]:
        thread = thread_key(principal, thread_id)
        await queues.drop_unread(thread, letter_id)
        return await queues.view(thread)
