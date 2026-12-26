"""The person and the computer their agents use, over HTTP: is it on, who has it in hand, its screen live or as a
picture, a secret typed into a page past the agent, and taking it away. Nobody's computer but one's own can be asked
for: no route takes a person's name."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastapi import Depends, FastAPI, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, SecretStr

from keystone.computer import Computer, ComputerError, ComputerRefusedError, Computers
from keystone.computer.watching import NotVncError, Tickets, watch
from keystone.core.addresses import host_of
from keystone.core.principal import Principal, public_thread, thread_key
from keystone.server.capabilities import COMPUTER, requires
from keystone.server.errors import refuse_with

if TYPE_CHECKING:
    from keystone.agents import Keystone

Owner = Annotated[Principal, Depends(requires(COMPUTER))]
CLOSED = 1008
"""The web socket's code for: not allowed."""


class Hand(BaseModel):
    to: Literal["person", "agent"]
    show: str | None = Field(default=None, pattern=r"^https?://", max_length=2_000, description=(
        "for the person: a page to have open when they take it"))


class Secret(BaseModel):
    ref: str = Field(max_length=40)
    site: str = Field(max_length=300)
    value: SecretStr = Field(max_length=2_000)


def _state(computer: Computer | None, person: Principal) -> dict[str, Any]:
    desks = [d for d in computer.desks.values() if d.url.startswith("http") and d.chat
             and d.chat == thread_key(person, public_thread(d.chat))] if computer and computer.running else []
    return {"running": bool(computer and computer.running), "hand": computer.hand if computer else "agent",
            "shows": bool(computer and computer.shows),
            "desks": [{"thread_id": public_thread(d.chat or ""), "site": host_of(d.url)} for d in desks]}


def _chat(person: Principal, thread_id: str | None) -> str | None:
    return thread_key(person, thread_id) if thread_id else None


def _theirs(computers: Computers, person: Principal, thread_id: str | None) -> Computer:
    found = computers.of(person, _chat(person, thread_id))
    if found is None or not found.running:
        raise ComputerRefusedError("your computer is not on", fix="switch it on: POST /computer/hand")
    return found


def computer_routes(app: FastAPI, keystone: Keystone) -> None:
    computers = keystone.computers
    refuse_with(app, 503, ComputerError)
    refuse_with(app, 409, ComputerRefusedError)

    @app.get("/computer")
    async def state(person: Owner, thread_id: str | None = None) -> dict[str, Any]:
        """Whether it runs, who has it in hand, whether its screen shows anything, and which chats have a page open on
        it (`desks`). `thread_id` matters where each chat has its own."""
        return _state(computers.of(person, _chat(person, thread_id)), person)

    @app.post("/computer/hand")
    async def hand(to: Hand, person: Owner, thread_id: str | None = None) -> dict[str, Any]:
        """Take it over, or give it back; it is switched on if need be. A run that waits for it goes on when its
        question is answered."""
        chat = _chat(person, thread_id)
        found = await computers.ready(person, chat)
        await found.give(to.to, chat)
        if to.show and to.to == "person":
            await found.desk(chat).ask("open", url=to.show, for_person=True)
        return _state(found, person)

    @app.post("/computer/secret", status_code=204)
    async def secret(given: Secret, person: Owner, thread_id: str | None = None) -> None:
        """Type it into the field an agent asked it for (`secret` of its question). It is not kept."""
        desk = _theirs(computers, person, thread_id).desk(_chat(person, thread_id))
        await desk.enter(given.ref, given.value.get_secret_value(), given.site)

    @app.delete("/computer", status_code=204)
    async def remove(person: Owner, thread_id: str | None = None) -> None:
        """Take it away with its files and sign-ins. The next use starts a new one."""
        await computers.remove(person, _chat(person, thread_id))

    _screen_routes(app, computers)


def _screen_routes(app: FastAPI, computers: Computers) -> None:
    tickets = Tickets()

    @app.get("/computer/screen")
    async def screen(person: Owner, thread_id: str | None = None) -> Response:
        """The screen as it is now, a picture."""
        found = await _theirs(computers, person, thread_id).ask("screen", for_person=True)
        return Response(base64.b64decode(found["picture"]), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})

    @app.get("/computer/desk")
    async def desk(person: Owner, thread_id: str) -> Response:
        """The page a chat has open there as it is now, a picture, whichever is in front."""
        found = _theirs(computers, person, thread_id).desks.get(_chat(person, thread_id))
        if found is None or not found.url:
            raise ComputerRefusedError("this chat has no page open")
        return Response(await found.glance(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.post("/computer/view")
    async def view(person: Owner, thread_id: str | None = None) -> dict[str, str]:
        """Where a VNC client (noVNC) finds the live screen, with the page of that chat in front: a web socket that
        opens once, within half a minute."""
        found = _theirs(computers, person, thread_id)
        if thread_id and found.hand == "agent":
            await found.ask("show", for_person=True, who=_chat(person, thread_id), raised=False)
        return {"path": f"/computer/view/{tickets.give(found)}"}

    @app.websocket("/computer/view/{ticket}")
    async def live(socket: WebSocket, ticket: str) -> None:
        try:
            computer = tickets.take(ticket)
        except ComputerRefusedError as exc:
            await socket.close(CLOSED, exc.message)
            return
        await socket.accept("binary" if "binary" in socket.scope.get("subprotocols", []) else None)
        try:
            await watch(computer, socket.receive_bytes, socket.send_bytes)
            await socket.close()
        except (WebSocketDisconnect, NotVncError, RuntimeError):
            pass  # the client is gone, or was none
