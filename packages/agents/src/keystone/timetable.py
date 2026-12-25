"""What code does for people at a time, each once over all servers: send what waited for the end of their quiet hours,
write a brief, remind them. No model decides any of it. A part of keystone names its work (`on`), and says for a person
when it is to be done (`plan`)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from keystone.core.background import every
from keystone.core.errors import KeystoneError
from keystone.core.principal import Principal, kept_person, person_of
from keystone.core.results import utcnow
from keystone.core.standing.schedule import zone
from keystone.storage.dues import Due, DuesHere, DueStore, LastingDues
from keystone.storage.shared import StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone

log = logging.getLogger("keystone.timetable")

LOOK_S = 15.0
LEASE = timedelta(minutes=5)
"""Work that takes longer is taken for that of a server that is gone, and done again."""
AT_ONCE = 4

Next = Callable[[Due | None], tuple[datetime | None, dict[str, Any]] | None]
"""When it is to be done from now on, and what is kept for it; None: never again. It is given what is planned now."""
Work = Callable[[Due], Awaitable[Next]]


def again_at(moment: datetime) -> Next:
    """The same as it is planned now, at this moment."""
    return lambda there: (moment, there.data) if there is not None else None


async def _as_kept(kept: dict[str, Any]) -> Principal | None:
    return person_of(kept)


class Timetable:
    def __init__(self, keystone: Keystone, *, store: DueStore | None = None, now: Callable[[], datetime] = utcnow
                 ) -> None:
        self.keystone = keystone
        self.now = now
        self.store: StoreInUse[DueStore] = StoreInUse(keystone, store, DuesHere, LastingDues)
        self.again: Callable[[dict[str, Any]], Awaitable[Principal | None]] = _as_kept
        """A person as they are now, with a fresh token; None when they must sign in first. A server puts its own."""
        self.on_settings: list[Callable[[Principal], Awaitable[object]]] = []
        """Each called with a person whose settings are others than before."""
        self._work: dict[str, Work] = {}
        keystone.services["timetable"] = self

    def on(self, what: str, work: Work) -> None:
        """Who does this kind of work. It fails: it is done again when the time it had is over."""
        self._work[what] = work

    async def plan(self, person: Principal, what: str, rule: Next, *, about: str = "", known: bool = True
                   ) -> Due | None:
        """Say when this is to be done for the person. One of each kind for a person, or for each thing it is about.
        `known`: they are here as they signed in. Of a colleague that somebody named, no more is known than the name:
        what is kept of them stays."""
        owner, id_ = person.hashed_id(), _id(person.hashed_id(), what, about)

        def planned(there: Due | None) -> Due | None:
            if (then := rule(there)) is None:
                return None
            at, data = then
            taken = there.taken_until if there is not None else None
            return Due(id=id_, owner=owner, what=what, at=at, taken_until=taken, data=data,
                       person=kept_person(person) if known or there is None else there.person)

        return await (await self.store()).put(owner, id_, planned)

    async def planned(self, person: Principal, what: str, *, about: str = "") -> Due | None:
        return await (await self.store()).get(person.hashed_id(), _id(person.hashed_id(), what, about))

    async def person(self, due: Due) -> Principal | None:
        """Who it is for, as they are now. Whoever a sign-in gives, it is never somebody else."""
        found = await self.again(due.person)
        return found if found is not None and found.hashed_id() == due.owner else None

    async def known(self, due: Due) -> tuple[Principal, bool]:
        """Who it is for, and whether they are signed in. Who is not still has what is kept of their own, and nothing
        that rests on a role."""
        if (person := await self.person(due)) is not None:
            return person, True
        kept = Principal.model_validate(due.person["person"])
        return kept.model_copy(update={"roles": frozenset(), "scopes": frozenset()}), False

    async def changed(self, person: Principal) -> None:
        """They set something else (`preferences`): what is planned by their settings is planned anew."""
        for tell in self.on_settings:
            await tell(person)

    async def zone(self, person: Principal) -> ZoneInfo:
        """The person's own time zone: what they set, else what their sign-in says, else the project's."""
        preferences, pack = self.keystone.services.get("preferences"), self.keystone.pack
        own = (await preferences.of(person))["timezone"] if preferences else None
        for name in (own, person.timezone):
            try:
                if name:
                    return zone(name)
            except KeystoneError:
                continue
        return zone(pack.calendar.timezone if pack is not None else "UTC")

    async def watch(self) -> None:
        """Do what is due, again and again."""
        if self._work:
            await every(LOOK_S, self.look, "what was due could not be done")

    async def look(self) -> None:
        """Do what is due now."""
        await asyncio.gather(*(self._all(what) for what in self._work))

    async def _all(self, what: str) -> None:
        store = await self.store()
        while due := await store.take(what, self.now(), self.now() + LEASE, most=AT_ONCE):
            await asyncio.gather(*(self._one(store, one) for one in due))
            if len(due) < AT_ONCE:
                return

    async def _one(self, store: DueStore, due: Due) -> None:
        try:
            rule = await self._work[due.what](due)

            def done(there: Due | None) -> Due | None:
                then = rule(there) if there is not None else None
                return there.model_copy(update={"at": then[0], "data": then[1], "taken_until": None}
                                        ) if there is not None and then is not None else None

            await store.put(due.owner, due.id, done)
        except Exception:
            log.exception("%s could not be done for a person", due.what)


def _id(owner: str, what: str, about: str) -> str:
    return f"{what}/{owner}/{about}"
