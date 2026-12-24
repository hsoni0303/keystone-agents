"""What a person was told, over HTTP: `GET /notices`, `POST /notices/seen` and, as it comes, `GET /notices/stream`; and
what this server tells: how a run ended that nobody watched, and what its agents put on a to-do list there."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from ag_ui.core import CustomEvent, RunErrorEvent
from fastapi import Depends, FastAPI, Request
from fastapi.responses import StreamingResponse

from keystone.agents.unattended import asked_alone
from keystone.core.errors import NotFoundError
from keystone.core.events import Event
from keystone.core.principal import Principal, public_thread
from keystone.core.results import utcnow
from keystone.notices import Notices
from keystone.server.capabilities import NOTICES, OTHER_AGENTS, STANDING, features_on, requires
from keystone.server.chats import Chats
from keystone.server.paging import Paged
from keystone.server.run import Run
from keystone.server.told import Seen, told_stream
from keystone.storage import Notice
from keystone.storage.shared import Place

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.notices")
Person = Annotated[Principal, Depends(requires(NOTICES))]
LOOKS_AGAIN_S = 2.0
"""So long after the end a person who follows the run, or takes it up again, has seen it."""
WHAT = {"finished": "finished", "waiting": "answer", "failed": "failed"}
"""What is told of how a run ended. One that was stopped was stopped by its person."""
ON_LIST = {"keystone.todo.added": "accept", "keystone.todo.reported": "check"}


def _at(notice: Notice) -> Place:
    return notice.at, notice.id


def _shown(notice: Notice) -> dict[str, Any]:
    return notice.model_dump(mode="json", exclude={"owner", "thread", "together"}) | {
        "about": public_thread(notice.about), "thread_id": notice.chat}


class Watch:
    """Tells people of the runs of this server that ended while they were not looking."""

    def __init__(self, notices: Notices, chats: Chats) -> None:
        self.notices = notices
        self.chats = chats

    async def ended(self, run: Run) -> None:
        if self.notices and run.person:
            self.notices.beside.start(self._look(run))

    async def _look(self, run: Run) -> None:
        await asyncio.sleep(LOOKS_AGAIN_S)
        try:
            await self._tell(run, Principal.model_validate(run.person["person"]))
        except Exception:
            log.exception("nobody was told how run %s ended", run.key[1])

    async def _tell(self, run: Run, person: Principal) -> None:
        thread = run.key[0]
        if run.watched:
            await self.notices.settle("chat", thread)
            return
        apps = self.notices.keystone.services.get("chat_apps")
        chat = await self.chats.store.get(thread)
        if person.channel in {OTHER_AGENTS, *(apps.apps if apps else ())} or (  # told there
                chat is None or await self.chats.incognito(person, chat)):
            return
        await self._tell_of_list(run, person)
        what = WHAT.get(run.outcome or "")
        if what is None or asked_alone(run.request.get("forwardedProps")) is not None:  # a standing agent tells itself
            return
        last = run.events[-1] if run.events else None
        await self.notices.tell(person, "chat", what, thread, chat.title, run.key[1], thread=thread, run_id=run.key[1],
                                waits=what == "answer", text=last.message if isinstance(last, RunErrorEvent) else "")

    async def _tell_of_list(self, run: Run, person: Principal) -> None:
        todos = self.notices.keystone.services.get("todos")
        for event in run.events:
            if not todos or not isinstance(event, CustomEvent) or event.name not in ON_LIST:
                continue
            what = ON_LIST[event.name]
            try:
                todo = await todos.get(person, event.value["data"]["id"])
            except NotFoundError:
                continue
            if (todo.state == "suggested") if what == "accept" else (todo.report is not None):
                await self.notices.todo(person, todo, what)


def notice_routes(app: FastAPI, keystone: Keystone, chats: Chats) -> Notices:
    """`Notices` made for the Keystone before are used. They have work to do beside the routes (`watch`)."""
    notices: Notices = keystone.service("notices", Notices)
    chats.runs.on_done.append(Watch(notices, chats).ended)
    if (todos := keystone.services.get("todos")) is not None:
        todos.on_edit.append(partial(notices.settle, "todo"))
    standing = keystone.services.get("standing")
    if notices and standing is not None and standing.notify is None:
        standing.notify = notices.pass_on_news

    def of(person: Principal) -> Callable[..., Awaitable[list[Notice]]]:
        return partial(notices.page, person, standing=STANDING in features_on(keystone, app.state.config, person))

    @app.get("/notices")
    async def listed(person: Person, page: Paged, unseen: bool = False) -> dict[str, Any]:
        """What happened while they were away, the newest first."""
        if page.after is None:
            await notices.catch_up(person)
        found, more = await page.of(partial(of(person), unseen=unseen), _at)
        return {"notices": [_shown(n) for n in found], "next": more}

    @app.post("/notices/seen")
    async def seen(person: Person, body: Seen | None = None) -> dict[str, int]:
        return {"seen": await notices.seen(person, body.ids if body else None)}

    @app.get("/notices/stream")
    async def stream(request: Request, person: Person, after: str | None = None) -> StreamingResponse:
        """Notices as they come, each a `keystone.notice.told` event, from `Last-Event-ID` (or `?after=`) on, or from
        now."""
        async def told(found: list[Notice]) -> list[Event]:
            return [Event(type="notice.told", data=_shown(n), at=n.at) for n in found]

        return told_stream(request, after, of(person), told, utcnow)

    return notices
