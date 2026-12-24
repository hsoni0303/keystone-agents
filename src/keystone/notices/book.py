"""The notices of people. Each is told once, for something that happened while nobody watched. What standing agents tell
is kept with them (`keystone.standing`) and read into the same list here."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from keystone.core.background import Background, every
from keystone.core.plugins import build_impl
from keystone.core.principal import Principal
from keystone.core.project import settings_of
from keystone.core.quiet import NONE, Quiet, hours_of
from keystone.core.requests import Colleague, Request
from keystone.core.results import utcnow
from keystone.core.standing import News, StandingAgent
from keystone.core.todos import Todo
from keystone.notices.config import NoticesConfig
from keystone.notices.reminding import Reminders
from keystone.storage import Due, LastingNotices, Notice, NoticesHere, NoticeStore
from keystone.storage.notices import Kind, as_one, notice_id
from keystone.storage.shared import PAGE, Place, StoreInUse, paged
from keystone.timetable import Next, Timetable, again_at

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.notices")
Deliver = Callable[[Notice, Principal], Any]
SWEEP_SECONDS = 3600.0
FOR_OWNERS = {"approve": "approved", "send_back": "sent_back", "record": "done"}
"""Steps of a colleague that the one who asked is told, and what the notice says happened."""

HELD = "notices.held"
"""What the timetable calls the sending of what happened in a person's quiet hours."""
MOST_SENT = 200


class Notices:
    def __init__(self, keystone: Keystone, config: NoticesConfig | Mapping[str, Any] | None = None, *,
                 store: NoticeStore | None = None) -> None:
        """`config`: the project's `notices:` section unless given."""
        self.keystone = keystone
        self.config, self.given = settings_of(NoticesConfig, "notices", keystone.project, config)
        self.deliver: Deliver | None = build_impl(self.config.deliver) if self.config.deliver else None
        self.store: StoreInUse[NoticeStore] = StoreInUse(keystone, store, NoticesHere, LastingNotices)
        self.beside = Background()
        """What is being told: none of it holds up what happened."""
        keystone.services["notices"] = self
        keystone.on_forget.append(self._chat_deleted)
        keystone.on_close.append(self._sent)
        keystone.requests.on_step.append(self._request_moved)
        self.timetable: Timetable = keystone.service("timetable", Timetable)
        self.timetable.on(HELD, self._send_held)
        self.timetable.on_settings.append(self._look_again)
        self.reminders = Reminders(self, self.config.remind) if self.config.remind is not None else None

    def __bool__(self) -> bool:
        return self.keystone.features.notices and self.given

    # telling

    async def tell(self, person: Principal, kind: Kind, what: str, about: str, title: str, *of: object, **more: Any
                   ) -> None:
        """Put it in the person's list and pass it on, unless they were told. `of`: what sets it apart from another
        about the same thing. That this fails is no matter of what happened."""
        notice = Notice(id=notice_id(person.hashed_id(), kind, about, what, *of), owner=person.hashed_id(), kind=kind,
                        what=what, about=about, title=title, **more)
        await self.tell_all(person, [notice])

    async def tell_all(self, person: Principal, notices: Sequence[Notice]) -> None:
        """Put these in the person's list, and pass on together those they were not told of before."""
        new = []
        for notice in notices:
            try:
                new += [notice] if await (await self.store()).tell(notice) else []
            except Exception:
                log.exception("a notice about %s could not be kept", notice.kind)
        if new:
            self.beside.start(self._pass_on(new, person))

    async def settle(self, kind: Kind, about: str) -> None:
        """It is dealt with: whoever was told of it before need not look any more."""
        if self:
            await (await self.store()).settle(kind, about, utcnow())

    async def _pass_on(self, notices: Sequence[Notice], person: Principal) -> None:
        if self.deliver is None:
            return
        try:
            wanted = [n for n in notices if await self._wanted(n, person)]
            until = await self._quiet_until(person) if wanted else None
            if until is not None:
                held = [n for n in wanted if not {n.kind, f"{n.kind}.{n.what}"} & set(self.config.breaks_through)]
                wanted = [n for n in wanted if n not in held]
                await self._hold([n.id for n in held], person, until)
            await self._send(wanted, person)
        except Exception:
            log.exception("%d notice(s) were not passed on", len(notices))

    async def _send(self, notices: Sequence[Notice], person: Principal) -> None:
        if self.deliver is None or not notices:
            return
        told = self.deliver(as_one(notices, self.timetable.now(), self.keystone.display), person)
        if inspect.isawaitable(told):
            await told

    # quiet hours

    async def _quiet_until(self, person: Principal) -> datetime | None:
        """When the quiet hours end that the person has now."""
        preferences = self.keystone.services.get("preferences")
        if not preferences:
            return None
        wish = await preferences.of(person)
        quiet = Quiet(hours=None if wish["quiet_hours"] == NONE else hours_of(wish["quiet_hours"]),
                      days=frozenset(wish["quiet_days"]))
        return quiet.until(self.timetable.now(), await self.timetable.zone(person))

    async def _hold(self, ids: Sequence[str], person: Principal, until: datetime) -> None:
        if ids:
            await self.timetable.plan(person, HELD, lambda there: (until, {
                "ids": [*(there.data["ids"] if there else []), *ids]}))

    async def _look_again(self, person: Principal) -> None:
        """They set other quiet hours: what waits goes out when these end, which may be now."""
        if await self.timetable.planned(person, HELD) is not None:
            await self.timetable.plan(person, HELD, again_at(self.timetable.now()))

    async def _send_held(self, due: Due) -> Next:
        """Their quiet hours are over: send together what they have not seen meanwhile and still want to be sent."""
        person, ids = Principal.model_validate(due.person["person"]), set(due.data["ids"])
        if (until := await self._quiet_until(person)) is not None:
            return again_at(until)
        waits = [n for n in await self.page(person, unseen=True, limit=MOST_SENT) if n.id in ids]
        try:
            await self._send([n for n in waits if await self._wanted(n, person)], person)
        except Exception:
            log.exception("what a person was told in their quiet hours was not passed on")

        def left(there: Due | None) -> tuple[datetime | None, dict[str, Any]] | None:
            later = [id for id in there.data["ids"] if id not in ids] if there is not None else []
            return (self.timetable.now(), {"ids": later}) if later else None

        return left

    async def _wanted(self, notice: Notice, person: Principal) -> bool:
        """As the person set it (`preferences`)."""
        preferences = self.keystone.services.get("preferences")
        wish = (await preferences.of(person))["notify"] if preferences else "all"
        return wish == "all" or (wish == "waiting" and notice.waits)

    async def _request_moved(self, request: Request, _: Principal) -> None:
        """A person took a step with a request: whoever it is with now is told."""
        if not self:
            return
        await self.settle("request", request.id)
        step = request.steps[-1]
        if step.action == "send":
            for colleague in await self.deciders(request):
                await self._ask_to_decide(self._as_person(colleague, request), [request], known=False)
        elif step.action in FOR_OWNERS and step.by.user_id != request.owner.user_id:
            back = step.action == "send_back"
            await self.tell(self._as_person(request.owner, request), "request", FOR_OWNERS[step.action], request.id,
                            request.title, step.at, text=step.note, waits=back)

    async def deciders(self, request: Request) -> list[Colleague]:
        """Those known by name: whom it is addressed to, or the kind's people and whom the directory finds."""
        if request.approver is not None:
            return [request.approver]
        owner = self._as_person(request.owner, request)
        found = await self.keystone.requests.deciders(request, owner)
        return found if found is not None else [Colleague(user_id=p) for p in request.people if p != owner.user_id]

    async def _ask_to_decide(self, person: Principal, requests: Sequence[Request], *, known: bool = True) -> None:
        for request in requests:
            await self.tell(person, "request", "decide", request.id, request.title, request.version, waits=True,
                            text=request.reason, at=request.updated_at)
        if self.reminders is not None and requests:
            await self.reminders.add(person, requests, known=known)

    @staticmethod
    def _as_person(colleague: Colleague, request: Request) -> Principal:
        return Principal(user_id=colleague.user_id, name=colleague.name, workspace=request.workspace)

    async def todo(self, person: Principal, todo: Todo, what: str) -> None:
        """An agent put an item on their list for them to accept, or said how the work on one went."""
        await self.tell(person, "todo", what, todo.id, todo.title, todo.updated_at, waits=True, text=todo.report or "",
                        thread=todo.work if what == "check" else todo.thread)

    async def pass_on_news(self, news: News, agent: StandingAgent) -> None:
        """What a standing agent told goes the same way out (`Standing.notify`)."""
        await self._pass_on([_of(news)], Principal.model_validate(agent.person["person"]))

    # reading

    async def page(self, person: Principal, *, standing: bool = True, unseen: bool = False, limit: int = PAGE,
                   after: Place | None = None) -> list[Notice]:
        """What the person was told, the newest first. `standing`: what their standing agents told too."""
        book = self.keystone.services.get("standing") if standing else None
        found = await (await self.store()).page(person.hashed_id(), unseen=unseen, limit=limit, after=after)
        if book is not None:
            found += map(_of, await book.news(person, unseen=unseen, limit=limit, after=after))
        return paged(found, lambda n: (n.at, n.id), limit, after)

    async def catch_up(self, person: Principal) -> None:
        """Tell the person of requests that wait for them by their role: who has a role is known when they come."""
        await self._ask_to_decide(person, await self.keystone.requests.page(person, "waiting"))

    async def seen(self, person: Principal, ids: Sequence[str] | None = None) -> int:
        """Mark these as seen, or all; how many were new."""
        standing = self.keystone.services.get("standing")
        return await (await self.store()).seen(person.hashed_id(), utcnow(), ids) + (
            await standing.seen(person, ids) if standing is not None else 0)

    # keeping

    async def watch(self) -> None:
        """Drop the old ones, now and once an hour."""
        if self:
            await every(SWEEP_SECONDS, self._drop_old, "old notices could not be dropped")

    async def _drop_old(self) -> None:
        await (await self.store()).drop_old(utcnow() - timedelta(days=self.config.keep_days))

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).leave_chat(thread)

    async def _sent(self) -> None:
        await self.beside.settled()


def _of(news: News) -> Notice:
    return Notice(id=news.id, owner=news.owner, kind="standing", what=news.kind, about=news.agent, title=news.name,
                  text=news.text, waits=news.kind in ("question", "paused"), run_id=news.run_id, at=news.at,
                  thread=f"{news.owner}.{news.chat}" if news.chat else None, seen_at=news.seen_at)
