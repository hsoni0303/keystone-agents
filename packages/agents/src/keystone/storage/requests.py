"""The requests people send and approve. A change reads the request, applies one rule and writes it back while nobody
else can, so of two people acting at once only one can win. Who may do what is the rules' (`keystone.core.requests`);
the lists here follow the same ones."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, Protocol

from keystone.core.principal import Principal
from keystone.core.requests import Request, Status
from keystone.core.requests.rules import may_decide, owns, visible
from keystone.storage.database import Storage
from keystone.storage.shared import PAGE, Place, as_json, paged

Show = Literal["all", "mine", "waiting", "decided"]
"""The person's own; those waiting for their decision; those they decided on; or every one of these."""
Rule = Callable[[Request], Request]


class RequestStore(Protocol):
    async def add(self, request: Request) -> bool:
        """Keep a new one; False when it is there already."""
        ...

    async def get(self, id: str) -> Request | None: ...

    async def change(self, id: str, rule: Rule) -> Request | None:
        """Apply a rule to it as it stands; what the rule raises leaves it as it was."""
        ...

    async def page(self, person: Principal, show: Show = "all", *, status: Status | None = None, limit: int = PAGE,
                   after: Place | None = None) -> list[Request]:
        """The last changed first. Discarded ones only when asked for by `status`."""
        ...

    async def of_chat(self, thread: str) -> list[Request]: ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted: a draft goes with it, and what was sent to somebody stays."""
        ...


class RequestsHere:
    """Requests kept in this process."""

    def __init__(self) -> None:
        self._requests: dict[str, Request] = {}

    async def add(self, request: Request) -> bool:
        return self._requests.setdefault(request.id, request) is request

    async def get(self, id: str) -> Request | None:
        return self._requests.get(id)

    async def change(self, id: str, rule: Rule) -> Request | None:
        if id not in self._requests:
            return None
        self._requests[id] = rule(self._requests[id])
        return self._requests[id]

    async def page(self, person: Principal, show: Show = "all", *, status: Status | None = None, limit: int = PAGE,
                   after: Place | None = None) -> list[Request]:
        shows: dict[Show, Callable[[Request], bool]] = {
            "all": lambda r: visible(r, person), "mine": lambda r: owns(r, person),
            "waiting": lambda r: r.status == "sent" and may_decide(r, person),
            "decided": lambda r: visible(r, person) and r.decided_by is not None
            and r.decided_by.user_id == person.user_id}
        return paged((r for r in self._requests.values() if shows[show](r)
                      and (r.status == status if status else r.status != "discarded")),
                     lambda r: (r.updated_at, r.id), limit, after)

    async def of_chat(self, thread: str) -> list[Request]:
        return sorted((r for r in self._requests.values() if r.thread == thread), key=lambda r: (r.created_at, r.id))

    async def leave_chat(self, thread: str) -> None:
        for request in await self.of_chat(thread):
            if request.status == "draft":
                del self._requests[request.id]
            else:
                self._requests[request.id] = request.model_copy(update={"thread": None})


COLUMNS = "status, roles, people, approver, decided_by, thread, body, updated_at"
WAITING = ("status = 'sent' AND owner <> %(user)s AND (approver IS NULL OR approver = %(user)s) "
           "AND (roles && %(roles)s::text[] OR %(user)s = ANY(people))")
SHOWN: dict[Show, str] = {"mine": "owner = %(user)s", "waiting": WAITING, "decided": "decided_by = %(user)s",
                          "all": f"(owner = %(user)s OR decided_by = %(user)s OR ({WAITING}))"}
STATUS, NOT_DISCARDED = "status = %(status)s", "status <> 'discarded'"
# ruff: noqa: S608 - the only text put into these queries is the constants above


def _columns(request: Request) -> tuple[Any, ...]:
    return (request.status, request.roles, request.people, request.approver.user_id if request.approver else None,
            request.decided_by.user_id if request.decided_by else None, request.thread,
            as_json(request), request.updated_at)


class LastingRequests:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def add(self, request: Request) -> bool:
        return bool(await self.storage.do(
            f"INSERT INTO keystone_request (id, workspace, owner, {COLUMNS}) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
            (request.id, request.workspace, request.owner.user_id, *_columns(request))))

    async def get(self, id: str) -> Request | None:
        return await self.storage.record(Request, "SELECT body FROM keystone_request WHERE id = %s", (id,))

    async def change(self, id: str, rule: Rule) -> Request | None:
        async with self.storage.connection() as conn, conn.transaction():
            row = await (await conn.execute("SELECT body FROM keystone_request WHERE id = %s FOR UPDATE",
                                            (id,))).fetchone()
            if row is None:
                return None
            before = Request.model_validate(row["body"])
            after = rule(before)
            if after is not before:
                await conn.execute(f"UPDATE keystone_request SET ({COLUMNS}) = "
                                   "(%s, %s, %s, %s, %s, %s, %s, %s) WHERE id = %s", (*_columns(after), id))
            return after

    async def page(self, person: Principal, show: Show = "all", *, status: Status | None = None, limit: int = PAGE,
                   after: Place | None = None) -> list[Request]:
        older = "AND (updated_at, id) < (%(at)s, %(last)s) " if after else ""
        return await self.storage.records(
            Request, f"SELECT body FROM keystone_request WHERE workspace = %(workspace)s AND {SHOWN[show]} "
            f"AND {STATUS if status else NOT_DISCARDED} {older}"
            "ORDER BY updated_at DESC, id DESC LIMIT %(limit)s",
            {"workspace": person.workspace, "user": person.user_id, "roles": sorted(person.roles), "status": status,
             "limit": limit, "at": after[0] if after else None, "last": after[1] if after else None})

    async def of_chat(self, thread: str) -> list[Request]:
        found = await self.storage.records(Request, "SELECT body FROM keystone_request WHERE thread = %s", (thread,))
        return sorted(found, key=lambda r: (r.created_at, r.id))

    async def leave_chat(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_request WHERE thread = %s AND status = 'draft'", (thread,))
        for request in await self.of_chat(thread):
            await self.change(request.id, lambda r: r.model_copy(update={"thread": None}))
