"""A calendar on any server that speaks CalDAV (RFC 4791): a school's Nextcloud, iCloud, Fastmail and others."""

from __future__ import annotations

import base64
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urljoin
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import httpx

from keystone.connectors.api import Api, only_own, whole_day
from keystone.connectors.protocols import Access, Connector, Fields
from keystone.core.connectors import Busy, ConnectorError, Event, EventContent, address_of
from keystone.core.errors import ConfigError, require_extra
from keystone.core.http import this_machine
from keystone.core.words import phrase

DAV, CAL = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"
NOT_INVITED = phrase("It is in the calendar; this server doesn't write to guests, so nobody was invited.")
_FIND = '<propfind xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><prop>{}</prop></propfind>'
_QUERY = """<c:calendar-query xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<prop><c:calendar-data/></prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
<c:time-range start="{:%Y%m%dT%H%M%SZ}" end="{:%Y%m%dT%H%M%SZ}"/></c:comp-filter></c:comp-filter></c:filter>
</c:calendar-query>"""


def _basic(access: Access) -> str:
    said = f"{access.fields['username']}:{access.fields['password']}"
    return f"Basic {base64.b64encode(said.encode()).decode()}"


class CalDav(Connector):
    """`url`: where the server's CalDAV begins. `calendar`: the name of the one that new events go to; else the first.
    `also`: domains the server may refer to beside its own (iCloud: `[icloud.com]`). `domain`: what makes an address of
    a name people sign in with."""

    offers = ("calendar",)

    def __init__(self, url: str, *, calendar: str | None = None, read_only: bool = False, also: Sequence[str] = (),
                 domain: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not url.startswith("https://") and not this_machine(httpx.URL(url).host):
            raise ConfigError(f"'{url}' would be sent passwords unprotected", fix="use https")
        self.url, self.name, self.domain, self.sends = url, calendar, domain, not read_only
        self.transport = transport
        self.sign_in = Fields()
        self.api = Api("The calendar server", url, transport, sign=_basic, also=also)

    async def account(self, access: Access) -> str:
        await self._calendars(access)
        return address_of(access.address(self.domain))

    async def _found(self, access: Access, method: str, url: str, body: str, depth: int) -> list[tuple[str, Any]]:
        """The entries of a multistatus answer: each one's address and what it says."""
        answer = await self.api.asked(access, method, url, content=body.encode(), headers={
            "Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"})
        if b"<!DOCTYPE" in answer.content or b"<!ENTITY" in answer.content:
            raise ConnectorError("the calendar server sent what no answer has")
        try:
            tree = ElementTree.fromstring(answer.content)  # noqa: S314 - without a document type, as looked at above
        except ElementTree.ParseError as exc:
            raise ConnectorError("this is no CalDAV server, or not its CalDAV address") from exc
        return [(urljoin(url, (entry.findtext(f"{DAV}href") or "").strip()), entry)
                for entry in tree.iter(f"{DAV}response")]

    async def _place(self, access: Access, url: str, prop: str, tag: str) -> str:
        """The address a property of `url` names."""
        for _, entry in await self._found(access, "PROPFIND", url, _FIND.format(prop), 0):
            href = entry.findtext(f".//{tag}/{DAV}href")
            if href:
                return urljoin(url, href.strip())
        raise ConnectorError("the calendar server doesn't say where this person's calendars are", fix=(
            "check the CalDAV address under connectors.providers"))

    async def _calendars(self, access: Access) -> list[tuple[str, str]]:
        """The address and name of each calendar with events."""
        person = await self._place(access, self.url, "<current-user-principal/>", f"{DAV}current-user-principal")
        home = await self._place(access, person, "<c:calendar-home-set/>", f"{CAL}calendar-home-set")
        asked = "<resourcetype/><displayname/><c:supported-calendar-component-set/>"
        found = []
        for url, entry in await self._found(access, "PROPFIND", home, _FIND.format(asked), 1):
            kinds = [c.get("name") for c in entry.iter(f"{CAL}comp")]
            if entry.find(f".//{DAV}resourcetype/{CAL}calendar") is not None and (not kinds or "VEVENT" in kinds):
                found.append((url, entry.findtext(f".//{DAV}displayname") or ""))
        if not found:
            raise ConnectorError("there is no calendar in this account")
        return found

    async def events(self, access: Access, start: datetime, end: datetime) -> list[Event]:
        """Of all their calendars. Repeats are worked out here."""
        asked = _QUERY.format(start.astimezone(ZoneInfo("UTC")), end.astimezone(ZoneInfo("UTC")))
        own = access.address(self.domain).casefold()
        found = [event for url, _ in await self._calendars(access)
                 for _, entry in await self._found(access, "REPORT", url, asked, 1)
                 for data in entry.iter(f"{CAL}calendar-data") for event in _events(data.text or "", start, end, own)]
        return sorted(found, key=lambda e: (e.start, e.id))

    async def busy(self, access: Access, account: str, people: Sequence[str], start: datetime, end: datetime
                   ) -> list[Busy]:
        """Only their own: what others have in theirs isn't asked for."""
        return only_own(account, people, await self.events(access, start, end))

    async def create(self, access: Access, account: str, event: EventContent, key: str) -> str | None:
        """Put there under `key`, unless something is. The server invites the guests when it can (RFC 6638)."""
        calendars = await self._calendars(access)
        named = [url for url, name in calendars if self.name is None or name == self.name]
        if not named:
            raise ConnectorError(f"there is no calendar '{self.name}' in this account")
        invites = event.guests and "calendar-auto-schedule" in (
            await self.api.asked(access, "OPTIONS", named[0])).headers.get("DAV", "")
        await self.api.hand_over(access, f"{named[0].rstrip('/')}/{key}.ics", method="PUT",
                                 content=_written(event, account, key),
                                 headers={"If-None-Match": "*", "Content-Type": "text/calendar; charset=utf-8"})
        return NOT_INVITED if event.guests and not invites else None


def _written(event: EventContent, account: str, key: str) -> bytes:
    ical = require_extra("icalendar", "connectors")
    zone = ZoneInfo(event.timezone)
    start, end = event.start.astimezone(zone), event.end.astimezone(zone)
    guests = []
    for person in event.people:
        guest = ical.vCalAddress(f"mailto:{person}")
        guest.params |= {"PARTSTAT": "NEEDS-ACTION", "RSVP": "TRUE", "ROLE": "REQ-PARTICIPANT"}
        guests.append(guest)
    made = ical.Event.new(uid=key, summary=event.title, location=event.place or None, description=event.note or None,
                          start=start, end=end, attendees=guests or None,
                          organizer=ical.vCalAddress(f"mailto:{account}") if guests else None)
    calendar = ical.Calendar.new(subcomponents=[made])
    calendar.add_missing_timezones(start.date() - timedelta(days=366), end.date() + timedelta(days=366))
    return bytes(calendar.to_ical())


def _events(text: str, start: datetime, end: datetime, own: str) -> list[Event]:
    ical = require_extra("icalendar", "connectors")
    repeats = require_extra("recurring_ical_events", "connectors")
    try:
        found = repeats.of(ical.Calendar.from_ical(text)).between(start, end)
    except (ValueError, KeyError, ArithmeticError):  # an entry somebody's program wrote wrongly hides no other
        return []
    return [_event(e, start, own) for e in found]


def _event(entry: Any, near: datetime, own: str) -> Event:
    def at(value: date) -> datetime:
        if not isinstance(value, datetime):
            return whole_day(value.isoformat(), near)
        return value if value.tzinfo else value.replace(tzinfo=near.tzinfo)  # a "floating" time is local

    def address(value: Any) -> str:
        return str(value or "").removeprefix("mailto:").removeprefix("MAILTO:")

    declined = any(address(a).casefold() == own and a.params.get("PARTSTAT") == "DECLINED" for a in entry.attendees)
    return Event(id=f"{entry.uid} {entry.start.isoformat()}", title=str(entry.get("summary", "")),
                 start=at(entry.start), end=at(entry.end), all_day=not isinstance(entry.start, datetime),
                 place=str(entry.get("location", "")), note=str(entry.get("description", "")),
                 organizer=address(entry.get("organizer")), guests=[address(a) for a in entry.attendees],
                 busy=entry.get("transp") != "TRANSPARENT" and entry.get("status") != "CANCELLED" and not declined)
