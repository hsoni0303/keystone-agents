"""Gmail and Google Calendar over their HTTP APIs. The deployer registers the app at Google; the Gmail scopes are
"restricted" there, so an app for the public has to be verified by Google first."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Sequence
from datetime import UTC, datetime
from html import unescape
from itertools import batched
from typing import Any

import httpx
from pydantic import SecretStr

from keystone.connectors.api import Api, moment, plain_words, whole_day
from keystone.connectors.messages import people_in, read_message, words_of, write_message
from keystone.connectors.protocols import Access, Connector, File, MailQuery, News, OAuth
from keystone.core.connectors import Busy, Event, EventContent, Mail, MailContent, MailHead, Offer, Person
from keystone.core.errors import NotFoundError

MAIL = "/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/"
EVENTS = "/calendar/v3/calendars/primary/events"
AT_ONCE, MOST_NEWS, MOST_ASKED = 5, 50, 50
HEADERS = ("From", "To", "Cc", "Subject")


class Google(Connector):
    def __init__(self, client_id: str, client_secret: str | SecretStr, *,
                 offers: Sequence[Offer] = ("mail", "calendar"), read_only: bool = False,
                 authorize_url: str = "https://accounts.google.com/o/oauth2/v2/auth",
                 token_url: str = "https://oauth2.googleapis.com/token",  # noqa: S107 - an address
                 revoke_url: str = "https://oauth2.googleapis.com/revoke",
                 mail_url: str = "https://gmail.googleapis.com", calendar_url: str = "https://www.googleapis.com",
                 account_url: str = "https://openidconnect.googleapis.com",
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.offers, self.sends, self.transport = tuple(offers), not read_only, transport
        scopes: dict[Offer, tuple[str, ...]] = {
            "mail": ("gmail.readonly", *(() if read_only else ("gmail.send",))),
            "calendar": ("calendar.events.readonly" if read_only else "calendar.events", "calendar.freebusy")}
        self.sign_in = OAuth(
            authorize_url=authorize_url, token_url=token_url, revoke_url=revoke_url, client_id=client_id,
            client_secret=client_secret,
            scopes={o: tuple(SCOPE + s for s in scopes[o]) for o in self.offers}, base_scopes=("openid", "email"),
            issuer="https://accounts.google.com", extra={"access_type": "offline", "prompt": "consent"})
        self.mail = Api("Gmail", mail_url, transport)
        self.calendar = Api("Google Calendar", calendar_url, transport)
        self.accounts = Api("Google", account_url, transport)

    async def account(self, access: Access) -> str:
        return str((await self.accounts.get(access, "/v1/userinfo")).json()["email"])

    async def search(self, access: Access, query: MailQuery) -> list[MailHead]:
        asked = ["in:sent"] if query.sent else ["-in:sent", "-in:drafts"]
        asked += plain_words(query.words)
        if who := " ".join(plain_words(query.person)):
            asked.append(f"{'to' if query.sent else 'from'}:({who})")
        asked += [f"{name}:{int(at.timestamp())}" for name, at in (("after", query.since), ("before", query.until))
                  if at]
        asked += ["is:unread"] if query.unread else []
        found = await self.mail.get(access, f"{MAIL}/messages", params={"q": " ".join(asked),
                                                                        "maxResults": query.limit})
        return await self._heads(access, [m["id"] for m in found.json().get("messages", [])])

    async def _heads(self, access: Access, ids: Sequence[str]) -> list[MailHead]:
        few = asyncio.Semaphore(AT_ONCE)

        async def head(id: str) -> MailHead | None:
            async with few:
                try:
                    said = (await self.mail.get(access, f"{MAIL}/messages/{id}", params={
                        "format": "metadata", "metadataHeaders": list(HEADERS)})).json()
                except NotFoundError:  # deleted since it was listed
                    return None
            return _head(said)

        return [h for h in await asyncio.gather(*map(head, ids)) if h is not None]

    async def read(self, access: Access, id: str) -> Mail:
        said = (await self.mail.get(access, f"{MAIL}/messages/{_id(id)}", params={"format": "raw"})).json()
        return read_message(base64.urlsafe_b64decode(said["raw"] + "=="), said["id"], thread=said.get("threadId"),
                            at=_at(said), unread="UNREAD" in said.get("labelIds", []))

    async def send(self, access: Access, account: str, mail: MailContent, files: Sequence[File]) -> str | None:
        body = {"raw": base64.urlsafe_b64encode(write_message(account, mail, files)).decode()}
        if mail.answers is not None and mail.answers.thread:
            body["threadId"] = mail.answers.thread
        await self.mail.hand_over(access, f"{MAIL}/messages/send", json=body)
        return None

    async def news(self, access: Access, mark: str | None) -> News:
        """The mark is a `historyId`, which Gmail keeps for a week or more."""
        if mark is None:
            return News(mark=await self._now(access))
        found: dict[str, None] = {}
        page: str | None = None
        while True:
            try:
                said = (await self.mail.get(access, f"{MAIL}/history", params={
                    "startHistoryId": mark, "historyTypes": "messageAdded", "labelId": "INBOX",
                    **({"pageToken": page} if page else {})})).json()
            except NotFoundError:
                return News(mark=await self._now(access), missed=True)
            for step in said.get("history", []):
                found |= {added["message"]["id"]: None for added in step.get("messagesAdded", [])
                          if "INBOX" in added["message"].get("labelIds", [])}
                if len(found) >= MOST_NEWS:  # the rest at the next look
                    return News(mark=str(step["id"]), mails=await self._heads(access, list(found)))
            page = said.get("nextPageToken")
            if page is None:
                return News(mark=str(said["historyId"]), mails=await self._heads(access, list(found)))

    async def _now(self, access: Access) -> str:
        return str((await self.mail.get(access, f"{MAIL}/profile")).json()["historyId"])

    async def events(self, access: Access, start: datetime, end: datetime) -> list[Event]:
        found: list[Event] = []
        page: str | None = None
        while True:
            said = (await self.calendar.get(access, EVENTS, params={
                "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                "orderBy": "startTime", "maxResults": 250, **({"pageToken": page} if page else {})})).json()
            found += [_event(e, start) for e in said.get("items", []) if e.get("status") != "cancelled"]
            page = said.get("nextPageToken")
            if page is None:
                return found

    async def busy(self, access: Access, account: str, people: Sequence[str], start: datetime, end: datetime
                   ) -> list[Busy]:
        found: list[Busy] = []
        for some in batched(people, MOST_ASKED):
            said = (await self.calendar.ask(access, "/calendar/v3/freeBusy", {
                "timeMin": start.isoformat(), "timeMax": end.isoformat(), "items": [{"id": p} for p in some]})).json()
            for person in some:
                one = said.get("calendars", {}).get(person, {"errors": True})
                found.append(Busy(who=person, unknown=bool(one.get("errors")), times=[
                    (moment(t["start"]), moment(t["end"])) for t in one.get("busy", [])]))
        return found

    async def create(self, access: Access, account: str, event: EventContent, key: str) -> str | None:
        """`key` is the event's id at Google, so the same draft can't be there twice."""
        await self.calendar.hand_over(access, EVENTS, params={"sendUpdates": "all"}, json={
            "id": key, "summary": event.title, "location": event.place, "description": event.note,
            "start": {"dateTime": event.start.isoformat(), "timeZone": event.timezone},
            "end": {"dateTime": event.end.isoformat(), "timeZone": event.timezone},
            "attendees": [{"email": g} for g in event.people]})
        return None


def _event(said: dict[str, Any], near: datetime) -> Event:
    all_day = "date" in said["start"]
    guests = said.get("attendees", [])
    declined = any(g.get("self") and g.get("responseStatus") == "declined" for g in guests)
    start, end = (whole_day(said[k]["date"], near) if all_day else moment(said[k]["dateTime"]) for k in
                  ("start", "end"))
    return Event(id=said["id"], title=said.get("summary", ""), start=start, end=end, all_day=all_day,
                 place=said.get("location", ""), note=words_of(said.get("description", "")),
                 organizer=said.get("organizer", {}).get("email", ""), guests=[g["email"] for g in guests if
                                                                               "email" in g],
                 busy=said.get("transparency") != "transparent" and not declined)


def _id(id: str) -> str:
    if not id.isalnum():
        raise NotFoundError(f"no mail '{id[:80]}'")
    return id


def _at(said: dict[str, Any]) -> datetime | None:
    return datetime.fromtimestamp(int(said["internalDate"]) / 1000, UTC) if said.get("internalDate") else None


def _head(said: dict[str, Any]) -> MailHead:
    given = {h["name"].casefold(): h["value"] for h in said.get("payload", {}).get("headers", [])}
    labels = said.get("labelIds", [])
    return MailHead(id=said["id"], sender=next(iter(people_in(given.get("from", ""))), Person(address="")),
                    to=people_in(given.get("to", "")), cc=people_in(given.get("cc", "")),
                    subject=" ".join(given.get("subject", "").split()), preview=unescape(said.get("snippet", "")),
                    at=_at(said), unread="UNREAD" in labels)
