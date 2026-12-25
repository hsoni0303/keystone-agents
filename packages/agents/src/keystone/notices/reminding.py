"""Reminders to who can decide on a request that waits too long (`notices.remind`): one message a day at most, for all
that wait, and for each request no more of them than the project allows. Code decides and writes all of it."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from keystone.core.dates import day_and_month
from keystone.core.pack import calendar_of
from keystone.core.principal import Principal
from keystone.core.requests import Request, rules
from keystone.core.standing import Schedule
from keystone.core.words import phrase
from keystone.notices.config import RemindConfig
from keystone.storage import Due, Notice
from keystone.storage.notices import notice_id
from keystone.timetable import Next

if TYPE_CHECKING:
    from keystone.notices.book import Notices

log = logging.getLogger("keystone.notices")
REMIND = "requests.remind"
ASKED_ON = phrase("{who} asked on {day}")
"""What the timetable calls it."""


class Waiting(BaseModel):
    """A request that a person has to decide on."""

    version: int
    since: datetime
    """When it was sent, or they were last reminded of it."""
    days: int
    """How many from then until they are reminded."""
    count: int = 0
    """The reminders they had."""

    def ready(self, zone: ZoneInfo) -> datetime:
        """The start of the day that has its next reminder."""
        return datetime.combine(self.since.astimezone(zone).date() + timedelta(days=self.days), time(), zone)


class Kept(BaseModel):
    requests: dict[str, Waiting] = Field(default_factory=dict)


class Reminders:
    def __init__(self, notices: Notices, config: RemindConfig) -> None:
        self.notices, self.config = notices, config
        self.requests, self.timetable = notices.keystone.requests, notices.timetable
        self.calendar, self.display = calendar_of(notices.keystone.pack), notices.keystone.display
        self.timetable.on(REMIND, self._remind)
        self.timetable.on_settings.append(self._plan_anew)

    async def add(self, person: Principal, requests: Sequence[Request], *, known: bool = True) -> None:
        """These wait for the person's decision from now on. `known`: as in `Timetable.plan`."""
        try:
            there = await self.timetable.planned(person, REMIND)
            old = Kept.model_validate(there.data).requests if there is not None else {}
            new = {r.id: Waiting(version=r.version, since=r.steps[-1].at, days=days) for r in requests
                   if (days := self._first(r)) and not (r.id in old and old[r.id].version == r.version)}
            if new:
                await self._plan(person, new, known=known)
        except Exception:
            log.exception("the reminders of %d request(s) could not be planned", len(requests))

    def _first(self, request: Request) -> int:
        """After how many days the first one comes; 0: none does."""
        kind = self.requests.kinds.get(request.kind)
        own = kind.remind_after_days if kind is not None else 0
        return self.config.after_days if own is None else own

    async def _plan_anew(self, person: Principal) -> None:
        """They may live by another clock now."""
        if await self.timetable.planned(person, REMIND) is not None:
            await self._plan(person, {})

    async def _plan(self, person: Principal, changes: Mapping[str, Waiting | None], *, known: bool = True) -> None:
        zone = await self.timetable.zone(person)
        await self.timetable.plan(person, REMIND, self._next(changes, zone), known=known)

    def _next(self, changes: Mapping[str, Waiting | None], zone: ZoneInfo, *, reminded: bool = False) -> Next:
        """What waits with these changes, and when the next message is due. `reminded`: today's was just sent."""
        now, plan = self.timetable.now(), Schedule(every=self.config.every, at=(self.config.at,), timezone=zone.key)

        def planned(there: Due | None) -> tuple[datetime | None, dict[str, Any]] | None:
            old = Kept.model_validate(there.data).requests if there is not None else {}
            left = {id: w for id, w in (old | dict(changes)).items() if w is not None}
            if not left:
                return None
            data = Kept(requests=left).model_dump(mode="json")
            if there is not None and there.at is not None and there.at <= now and not reminded:
                return there.at, data
            first = min(w.ready(zone) for w in left.values()) - timedelta(seconds=1)
            return plan.next(max(now, first), self.calendar.weekend), data

        return planned

    async def _remind(self, due: Due) -> Next:
        if not self.notices:
            return lambda _: None
        person, signed_in = await self.timetable.known(due)
        now, zone = self.timetable.now(), await self.timetable.zone(person)
        changes: dict[str, Waiting | None] = {}
        told, earlier = list[Notice](), list[str]()
        for id, waiting in sorted(Kept.model_validate(due.data).requests.items(), key=lambda w: w[1].since):
            if waiting.ready(zone) > now:
                continue
            request = await self.requests.held(id)
            if request is None or request.status != "sent" or request.version != waiting.version:
                changes[id] = None
            elif await self._decides(person, request):
                told.append(self._notice(person, request, waiting, zone))
                earlier += [notice_id(due.owner, "request", id, "decide", request.version),
                            *(self._id(due.owner, request, n) for n in range(waiting.count))]
                changes[id] = Waiting(version=waiting.version, since=now, days=self.config.every_days,
                                      count=waiting.count + 1) if waiting.count + 1 < self.config.most else None
            elif signed_in:  # who is signed out may still have the role that decides
                changes[id] = None
        if told:
            await self.notices.seen(person, earlier)
            await self.notices.tell_all(person, told)
        return self._next(changes, zone, reminded=True)

    async def _decides(self, person: Principal, request: Request) -> bool:
        if request.kind not in self.requests.kinds:
            return False
        return rules.may_decide(request, person) or person.user_id in {
            c.user_id for c in await self.notices.deciders(request)}

    def _notice(self, person: Principal, request: Request, waiting: Waiting, zone: ZoneInfo) -> Notice:
        sent = request.steps[-1].at.astimezone(zone)
        owner = person.hashed_id()
        return Notice(id=self._id(owner, request, waiting.count), owner=owner, kind="request", what="remind",
                      about=request.id, title=request.title, waits=True, at=self.timetable.now(),
                      text=self.display.say(ASKED_ON, who=request.owner, day=day_and_month(sent, self.display)))

    @staticmethod
    def _id(owner: str, request: Request, count: int) -> str:
        return notice_id(owner, "request", request.id, "remind", request.version, count)
