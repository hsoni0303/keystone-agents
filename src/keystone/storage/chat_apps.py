"""Which account of a chat app is whose, the codes that link them, and which server reads an app's messages: in this
process or in Postgres. A code is kept as its hash."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Protocol

from keystone.core.chat_apps import Link
from keystone.core.results import utcnow
from keystone.storage.database import Storage
from keystone.storage.shared import as_json, one_at_a_time


class ChatAppStore(Protocol):
    async def links(self, owner: str) -> list[Link]: ...

    async def link(self, app: str, account: str) -> Link | None: ...

    async def add(self, link: Link) -> None:
        """Keep a link. The account's former person and the person's former account of that app lose theirs."""
        ...

    async def drop(self, app: str, owner: str) -> Link | None: ...

    async def move(self, link: Link, thread: str | None) -> None:
        """The person is in another chat now."""
        ...

    async def keep_code(self, app: str, hashed: str, person: dict[str, Any], owner: str, until: datetime) -> None:
        """A new code; the person's earlier one for that app is void."""
        ...

    async def whose_code(self, app: str, hashed: str, *, use: bool = False) -> dict[str, Any] | None:
        """The person a code is for, while it holds. `use`: it holds no more, whoever asks."""
        ...

    async def missed(self, app: str, account: str, within: timedelta, *, more: int = 0) -> int:
        """How many wrong codes an account sent lately, with `more` of them now."""
        ...

    async def hold(self, app: str, server: str, seconds: float) -> tuple[bool, str | None]:
        """Whether this server reads the app's messages for so long, and where the reading stands."""
        ...

    async def read_to(self, app: str, server: str, position: str) -> None: ...

    async def let_go(self, app: str, server: str) -> None: ...


class ChatAppsHere:
    """Links kept in this process."""

    def __init__(self) -> None:
        self._links: dict[tuple[str, str], Link] = {}
        self._codes: dict[tuple[str, str], tuple[str, dict[str, Any], datetime]] = {}
        self._misses: dict[tuple[str, str], list[datetime]] = {}
        self._position: dict[str, str] = {}

    async def links(self, owner: str) -> list[Link]:
        return sorted((found for found in self._links.values() if found.owner == owner), key=lambda found: found.app)

    async def link(self, app: str, account: str) -> Link | None:
        return self._links.get((app, account))

    async def add(self, link: Link) -> None:
        await self.drop(link.app, link.owner)
        self._links[link.app, link.account] = link

    async def drop(self, app: str, owner: str) -> Link | None:
        found = next((k for k in await self.links(owner) if k.app == app), None)
        return self._links.pop((app, found.account)) if found else None

    async def move(self, link: Link, thread: str | None) -> None:
        now = self._links.get((link.app, link.account))
        if now is not None and now.owner == link.owner:
            self._links[link.app, link.account] = now.model_copy(update={"thread": thread})

    async def keep_code(self, app: str, hashed: str, person: dict[str, Any], owner: str, until: datetime) -> None:
        self._codes[app, owner] = (hashed, person, until)

    async def whose_code(self, app: str, hashed: str, *, use: bool = False) -> dict[str, Any] | None:
        for key, (kept, person, until) in list(self._codes.items()):
            if key[0] == app and kept == hashed and until > utcnow():
                if use:
                    del self._codes[key]
                return person
        return None

    async def missed(self, app: str, account: str, within: timedelta, *, more: int = 0) -> int:
        since = utcnow() - within
        kept = [at for at in self._misses.get((app, account), []) if at > since] + [utcnow()] * more
        self._misses[app, account] = kept
        return len(kept)

    async def hold(self, app: str, server: str, seconds: float) -> tuple[bool, str | None]:
        return True, self._position.get(app)

    async def read_to(self, app: str, server: str, position: str) -> None:
        self._position[app] = position

    async def let_go(self, app: str, server: str) -> None:
        pass


class LastingChatApps:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def links(self, owner: str) -> list[Link]:
        return await self.storage.records(
            Link, "SELECT body FROM keystone_chat_app_link WHERE owner = %s ORDER BY app", (owner,))

    async def link(self, app: str, account: str) -> Link | None:
        return await self.storage.record(
            Link, "SELECT body FROM keystone_chat_app_link WHERE app = %s AND account = %s", (app, account))

    async def add(self, link: Link) -> None:
        async with self.storage.connection() as conn, conn.transaction():
            await one_at_a_time(conn, "keystone_chat_app_link", link.app)
            await conn.execute("DELETE FROM keystone_chat_app_link WHERE app = %s AND (owner = %s OR account = %s)",
                               (link.app, link.owner, link.account))
            await conn.execute("INSERT INTO keystone_chat_app_link (app, account, owner, body) VALUES (%s, %s, %s, %s)",
                               (link.app, link.account, link.owner, as_json(link)))

    async def drop(self, app: str, owner: str) -> Link | None:
        return await self.storage.record(
            Link, "DELETE FROM keystone_chat_app_link WHERE app = %s AND owner = %s RETURNING body", (app, owner))

    async def move(self, link: Link, thread: str | None) -> None:
        moved = link.model_copy(update={"thread": thread})
        await self.storage.do("UPDATE keystone_chat_app_link SET body = %s "
                              "WHERE app = %s AND account = %s AND owner = %s",
                              (as_json(moved), link.app, link.account, link.owner))

    async def keep_code(self, app: str, hashed: str, person: dict[str, Any], owner: str, until: datetime) -> None:
        await self.storage.do("DELETE FROM keystone_chat_app_code WHERE until < now()", ())
        await self.storage.do(
            "INSERT INTO keystone_chat_app_code (app, owner, hashed, person, until) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (app, owner) DO UPDATE SET (hashed, person, until) = "
            "(EXCLUDED.hashed, EXCLUDED.person, EXCLUDED.until)", (app, owner, hashed, as_json(person), until))

    async def whose_code(self, app: str, hashed: str, *, use: bool = False) -> dict[str, Any] | None:
        begin, end = ("DELETE FROM", " RETURNING person") if use else ("SELECT person FROM", "")
        row = await self.storage.row(  # one of these two, and nothing from outside
            f"{begin} keystone_chat_app_code WHERE app = %s AND hashed = %s AND until > now(){end}",
            (app, hashed))
        return dict(row["person"]) if row else None

    async def missed(self, app: str, account: str, within: timedelta, *, more: int = 0) -> int:
        for _ in range(more):
            await self.storage.do("INSERT INTO keystone_chat_app_miss (app, account, at) VALUES (%s, %s, now())",
                                  (app, account))
        await self.storage.do("DELETE FROM keystone_chat_app_miss WHERE at < now() - %s", (within,))
        return await self.storage.count("keystone_chat_app_miss WHERE app = %s AND account = %s", (app, account))

    async def hold(self, app: str, server: str, seconds: float) -> tuple[bool, str | None]:
        row = await self.storage.row(
            "INSERT INTO keystone_chat_app_reader AS r (app, server, until) VALUES (%s, %s, now() + %s) "
            "ON CONFLICT (app) DO UPDATE SET (server, until) = (EXCLUDED.server, EXCLUDED.until) "
            "WHERE r.server = EXCLUDED.server OR r.until < now() RETURNING position",
            (app, server, timedelta(seconds=seconds)))
        return row is not None, row["position"] if row else None

    async def read_to(self, app: str, server: str, position: str) -> None:
        await self.storage.do("UPDATE keystone_chat_app_reader SET position = %s WHERE app = %s AND server = %s",
                              (position, app, server))

    async def let_go(self, app: str, server: str) -> None:
        await self.storage.do("UPDATE keystone_chat_app_reader SET until = now() WHERE app = %s AND server = %s",
                              (app, server))
