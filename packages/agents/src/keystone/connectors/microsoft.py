"""Outlook and Microsoft 365 mail and calendars over Microsoft Graph. The deployer registers the app in Entra."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import batched
from typing import Any

import httpx
from pydantic import SecretStr

from keystone.connectors.api import Api, moment, only_own, plain_words, whole_day
from keystone.connectors.messages import read_message, write_message
from keystone.connectors.protocols import Access, Connector, File, MailQuery, News, OAuth
from keystone.core.connectors import (
    Busy,
    ConnectorError,
    Event,
    EventContent,
    Mail,
    MailContent,
    MailHead,
    Offer,
    Person,
)
from keystone.core.errors import NotFoundError
from keystone.core.results import utcnow

HEAD = "id,from,sender,toRecipients,ccRecipients,subject,bodyPreview,receivedDateTime,isRead,conversationId"
STAYS = {"Prefer": 'IdType="ImmutableId"'}
"""Ids that stay when a mail is moved to another folder."""
EVENT = "id,subject,start,end,isAllDay,isCancelled,location,bodyPreview,organizer,attendees,showAs,responseStatus"
IN_UTC = {"Prefer": 'outlook.timezone="UTC"'}
FREE = ("free", "workingElsewhere")
MOST_NEWS, MOST_ASKED = 50, 20
MOST_LOOKED_AT = 500
"""Mails with the words searched for, of which those that meet the conditions are taken."""
MOST_SENT = 4_000_000
"""Bytes Graph takes in one request."""
LATE = timedelta(minutes=10)
"""How long after a mail another may turn up that was received before it."""


class Microsoft(Connector):
    def __init__(self, client_id: str, client_secret: str | SecretStr | None = None, *, tenant: str = "common",
                 offers: Sequence[Offer] = ("mail", "calendar"), read_only: bool = False,
                 login_url: str = "https://login.microsoftonline.com",
                 graph_url: str = "https://graph.microsoft.com/v1.0",
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.offers, self.sends, self.transport = tuple(offers), not read_only, transport
        scopes: dict[Offer, tuple[str, ...]] = {
            "mail": ("Mail.Read", *(() if read_only else ("Mail.Send",))),
            "calendar": ("Calendars.Read" if read_only else "Calendars.ReadWrite",)}
        service = f"{login_url}/{tenant}/oauth2/v2.0"
        self.sign_in = OAuth(
            authorize_url=f"{service}/authorize", token_url=f"{service}/token", client_id=client_id,
            client_secret=client_secret,
            scopes={o: scopes[o] for o in self.offers}, base_scopes=("offline_access", "User.Read"),
            extra={"prompt": "select_account"})
        self.graph = Api("Microsoft 365", graph_url, transport)

    async def account(self, access: Access) -> str:
        me = (await self.graph.get(access, "/me", params={"$select": "mail,userPrincipalName"})).json()
        return str(me.get("mail") or me["userPrincipalName"])

    async def search(self, access: Access, query: MailQuery) -> list[MailHead]:
        """Graph takes either words or conditions: with words, the conditions are looked at here."""
        folder = "sentitems" if query.sent else "inbox"
        words = plain_words(query.words)
        words += [f"{'to' if query.sent else 'from'}:{w}" for w in plain_words(query.person)]
        asked: dict[str, Any] = {"$select": HEAD}
        if words:
            words += [f"received{sign}{at:%Y-%m-%d}" for sign, at in ((">=", query.since), ("<=", query.until)) if at]
            asked |= {"$search": f'"{" ".join(words)}"', "$top": 50}
        else:
            holds = [f"receivedDateTime {sign} {_utc(at)}" for sign, at in (("ge", query.since), ("lt", query.until))
                     if at]
            holds += ["isRead eq false"] if query.unread else []
            if holds and not (query.since or query.until):  # what is sorted by has to be among the conditions
                holds.insert(0, "receivedDateTime ge 1970-01-01T00:00:00Z")
            asked |= {"$orderby": "receivedDateTime desc", "$top": query.limit,
                      **({"$filter": " and ".join(holds)} if holds else {})}
        found: list[MailHead] = []
        said = (await self.graph.get(access, f"/me/mailFolders/{folder}/messages", params=asked, headers=STAYS)).json()
        looked_at = 0
        while True:
            looked_at += len(said["value"])
            found += [h for h in map(_head, said["value"])
                      if (not query.unread or h.unread) and h.at is not None and query.covers(h.at)]
            page = said.get("@odata.nextLink")
            if len(found) >= query.limit or not words or page is None or looked_at >= MOST_LOOKED_AT:
                return found[:query.limit]
            said = (await self.graph.get(access, page, headers=STAYS)).json()

    async def read(self, access: Access, id: str) -> Mail:
        if not re.fullmatch(r"[\w=-]+", id):
            raise NotFoundError(f"no mail '{id[:80]}'")
        head = _head((await self.graph.get(access, f"/me/messages/{id}", params={"$select": HEAD}, headers=STAYS)
                      ).json())
        raw = await self.graph.get(access, f"/me/messages/{id}/$value", headers=STAYS)
        return read_message(raw.content, id, at=head.at, unread=head.unread)

    async def send(self, access: Access, account: str, mail: MailContent, files: Sequence[File]) -> str | None:
        content = base64.b64encode(write_message(account, mail, files))
        if len(content) > MOST_SENT:
            raise ConnectorError("Microsoft 365 takes no mail of this size", fix="keep its files below 2 MB together")
        await self.graph.hand_over(access, "/me/sendMail", headers={"Content-Type": "text/plain"}, content=content)
        return None

    async def news(self, access: Access, mark: str | None) -> News:
        """The mark is the moment of the last mail and the ids seen shortly before it: it never runs out."""
        last: dict[str, Any] = json.loads(mark) if mark else {"at": _utc(utcnow()), "seen": {}}
        at, seen = moment(last["at"]), {id: moment(when) for id, when in last["seen"].items()}
        found: list[MailHead] = []
        page: str | None = f"/me/mailFolders/inbox/messages?$select={HEAD}&$top=50&$orderby=receivedDateTime asc" \
                           f"&$filter=receivedDateTime ge {_utc(at - LATE)}"
        while page is not None and (mark is None or len(found) < MOST_NEWS):
            said = (await self.graph.get(access, page, headers=STAYS)).json()
            found += [h for h in map(_head, said["value"]) if h.id not in seen]
            page = said.get("@odata.nextLink")
        found = found if mark is None else found[:MOST_NEWS]  # the rest at the next look
        seen |= {h.id: h.at for h in found if h.at is not None}
        at = max([at, *seen.values()])
        return News(mails=found if mark else [], mark=json.dumps({"at": _utc(at), "seen": {
            id: _utc(when) for id, when in seen.items() if when >= at - LATE}}))

    async def events(self, access: Access, start: datetime, end: datetime) -> list[Event]:
        found: list[Event] = []
        page: str | None = f"/me/calendarView?startDateTime={_utc(start)}&endDateTime={_utc(end)}&$select={EVENT}" \
                           "&$orderby=start/dateTime&$top=100"
        while page is not None:
            said = (await self.graph.get(access, page, headers=IN_UTC)).json()
            found += [_event(e, start) for e in said["value"] if not e.get("isCancelled")]
            page = said.get("@odata.nextLink")
        return found

    async def busy(self, access: Access, account: str, people: Sequence[str], start: datetime, end: datetime
                   ) -> list[Busy]:
        """What an organization shows of its people. A personal account can't ask: then only its own is known."""
        try:
            said = [entry for some in batched(people, MOST_ASKED) for entry in (await self.graph.ask(
                access, "/me/calendar/getSchedule", {"schedules": list(some), "startTime": _zoned(start),
                                                     "endTime": _zoned(end)}, headers=IN_UTC)).json()["value"]]
        except ConnectorError:
            return only_own(account, people, await self.events(access, start, end))
        there = {str(entry.get("scheduleId")).casefold(): entry for entry in said}
        return [_busy(p, there.get(p.casefold(), {"error": True})) for p in people]

    async def create(self, access: Access, account: str, event: EventContent, key: str) -> str | None:
        """Graph invites the guests itself. `key` goes along as the transaction, so it isn't made twice."""
        await self.graph.hand_over(access, "/me/events", json={
            "subject": event.title, "location": {"displayName": event.place}, "transactionId": key,
            "body": {"contentType": "text", "content": event.note},
            "start": _zoned(event.start), "end": _zoned(event.end),
            "attendees": [{"emailAddress": {"address": g}, "type": "required"} for g in event.people]})
        return None


def _zoned(at: datetime) -> dict[str, str]:
    return {"dateTime": _utc(at).removesuffix("Z"), "timeZone": "UTC"}


def _busy(who: str, said: dict[str, Any]) -> Busy:
    return Busy(who=who, unknown=bool(said.get("error")), times=[
        (moment(t["start"]["dateTime"]), moment(t["end"]["dateTime"])) for t in said.get("scheduleItems", [])
        if t.get("status") not in FREE])


def _event(said: dict[str, Any], near: datetime) -> Event:
    all_day = bool(said.get("isAllDay"))
    start, end = (whole_day(said[k]["dateTime"], near) if all_day else moment(said[k]["dateTime"]) for k in
                  ("start", "end"))
    return Event(id=said["id"], title=said.get("subject") or "", start=start, end=end, all_day=all_day,
                 place=(said.get("location") or {}).get("displayName") or "",
                 note=" ".join((said.get("bodyPreview") or "").split()),
                 organizer=_person(said.get("organizer")).address,
                 guests=[p.address for p in map(_person, said.get("attendees", [])) if p.address],
                 busy=said.get("showAs") not in FREE
                 and (said.get("responseStatus") or {}).get("response") != "declined")


def _utc(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _person(entry: dict[str, Any] | None) -> Person:
    found = (entry or {}).get("emailAddress", {})
    return Person(address=found.get("address") or "", name=found.get("name") or "")


def _head(said: dict[str, Any]) -> MailHead:
    return MailHead(id=said["id"], sender=_person(said.get("from") or said.get("sender")),
                    to=[_person(p) for p in said.get("toRecipients", [])],
                    cc=[_person(p) for p in said.get("ccRecipients", [])], subject=said.get("subject") or "",
                    preview=" ".join((said.get("bodyPreview") or "").split()), unread=not said.get("isRead", True),
                    at=moment(said["receivedDateTime"]) if said.get("receivedDateTime") else None)
