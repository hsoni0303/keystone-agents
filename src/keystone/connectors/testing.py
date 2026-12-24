"""What every connector must do, tried against a test account of yours or a fake of its service. Call it from a test:

```python
async def test_our_mail(fake):
    await check_mailbox(MailCase(OurMail(fake.url), Access(token="t"), "ana@example.org", fake.deliver, fake.sent))
```
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from keystone.connectors.protocols import Access, Calendar, Connector, File, MailBox, MailQuery
from keystone.core.connectors import Answered, EventContent, ExpiredError, MailContent
from keystone.core.errors import NotFoundError
from keystone.core.results import utcnow


@dataclass
class MailCase:
    """An account whose inbox is empty. `deliver(sender, subject, body)` puts a mail in it; `sent()` gives what left it
    so far, each as an `email.message.EmailMessage`. `refused`: access that the service doesn't take."""

    connector: Connector
    access: Access
    account: str
    deliver: Callable[[str, str, str], Any]
    sent: Callable[[], Sequence[Any]]
    refused: Access


async def check_mailbox(case: MailCase) -> None:
    """Sign-in, search, reading, one send with a file, an answer in its thread, and what is new."""
    box = case.connector
    assert "mail" in box.offers, "`offers` names mail"
    assert isinstance(box, MailBox), "it has search, read, send and news"
    assert (await box.account(case.access)).casefold() == case.account.casefold(), "account() says whose it is"
    await _refuses(case, box)
    start = await box.news(case.access, None)
    assert start.mails == [], "without a mark nothing is new yet"

    case.deliver("Ben Ode <ben@school.example>", "Trip on Friday", "The coach leaves at 08:40.\nBring a coat.")
    case.deliver("cleo@school.example", "Lunch menü", "Soup on Monday.")
    now = utcnow()
    found = await box.search(case.access, MailQuery())
    assert [h.subject for h in found] == ["Lunch menü", "Trip on Friday"], "the newest comes first"
    for query, subjects in ((MailQuery(words="coach"), ["Trip on Friday"]), (MailQuery(words="nothingofthekind"), []),
                            (MailQuery(words="menü"), ["Lunch menü"]),
                            (MailQuery(person="ben@school.example"), ["Trip on Friday"]),
                            (MailQuery(limit=1), ["Lunch menü"]), (MailQuery(unread=True, words="coat"),
                                                                   ["Trip on Friday"]),
                            (MailQuery(until=now - timedelta(days=2)), []), (MailQuery(sent=True), [])):
        got = [h.subject for h in await box.search(case.access, query)]
        assert got == subjects, f"{query!r} finds {subjects}, not {got}"
    trip = await box.read(case.access, found[1].id)
    assert (trip.sender.address, trip.sender.name) == ("ben@school.example", "Ben Ode"), "who it is from"
    assert trip.body.splitlines() == ["The coach leaves at 08:40.", "Bring a coat."], "the body as text"
    assert (await box.search(case.access, MailQuery(words="coach")))[0].unread, "reading doesn't mark it read"
    try:
        await box.read(case.access, found[1].id[:-1] + ("7" if found[1].id[-1] != "7" else "8"))
    except NotFoundError:
        pass
    else:
        raise AssertionError("a mail that isn't there is a NotFoundError")

    news = await box.news(case.access, start.mark)
    assert sorted(h.subject for h in news.mails) == ["Lunch menü", "Trip on Friday"], "both are new since the start"
    assert (await box.news(case.access, news.mark)).mails == [], "and only once"
    if box.sends:
        await _sends(case, box, trip.message_id, trip.id, trip.thread)


async def _refuses(case: MailCase, box: MailBox) -> None:
    try:
        await box.search(case.refused, MailQuery())
    except ExpiredError:
        return
    raise AssertionError("access that isn't taken is an ExpiredError")


async def _sends(case: MailCase, box: MailBox, message_id: str, id: str, thread: str | None) -> None:
    before = len(case.sent())
    answer = Answered(id=id, subject="Trip on Friday", message_id=message_id, thread=thread)
    await box.send(case.access, case.account, MailContent(
        to=("ben@school.example",), cc=("cleo@school.example",), subject="Re: Trip on Friday",
        body="Thank you.\n.\nUntil Friday – Ana", answers=answer), [File(name="list.csv", media_type="text/csv",
                                                                       data=b"name\nAna\n")])
    assert len(case.sent()) == before + 1, "one call sends one mail"
    mail = case.sent()[-1]
    assert [a.addr_spec for name in ("to", "cc") for a in mail[name].addresses] == [
        "ben@school.example", "cleo@school.example"], "to exactly these people"
    assert mail["from"].addresses[0].addr_spec == case.account, "from the account itself"
    assert mail.get_body().get_content().strip().splitlines() == ["Thank you.", ".", "Until Friday – Ana"]
    assert [p.get_filename() for p in mail.iter_attachments()] == ["list.csv"], "with its file"
    assert message_id in str(mail["in-reply-to"]), "as an answer to that mail"


@dataclass
class CalendarCase:
    """An account whose calendar is empty in May 2030. `invited()` gives the addresses that were invited so far, None
    where the service invites nobody. `colleague`: someone whose calendar can't be seen."""

    connector: Connector
    access: Access
    account: str
    invited: Callable[[], Sequence[str] | None]
    refused: Access
    colleague: str = "nobody@elsewhere.example"


async def check_calendar(case: CalendarCase) -> None:
    """Sign-in, one new event with a guest, reading it back, and who is free."""
    diary = case.connector
    assert "calendar" in diary.offers, "`offers` names calendar"
    assert isinstance(diary, Calendar), "it has events, busy and create"
    assert (await diary.account(case.access)).casefold() == case.account.casefold(), "account() says whose it is"
    first, last = datetime(2030, 5, 6, tzinfo=UTC), datetime(2030, 5, 8, tzinfo=UTC)
    try:
        await diary.events(case.refused, first, last)
    except ExpiredError:
        pass
    else:
        raise AssertionError("access that isn't taken is an ExpiredError")
    assert await diary.events(case.access, first, last) == []
    if not diary.sends:
        return
    start = datetime(2030, 5, 6, 9, 30, tzinfo=UTC)
    said = await diary.create(case.access, case.account, EventContent(
        title="Parents – evening", start=start, end=start + timedelta(hours=1), timezone="Europe/London",
        place="Hall; upstairs", note="Bring\nthe list", guests=("ben@school.example",)), "d0a1b2c3d4e5f")
    [event] = await diary.events(case.access, first, last)
    assert (event.title, event.start, event.end) == ("Parents – evening", start, start + timedelta(hours=1))
    assert (event.place, event.all_day, event.busy) == ("Hall; upstairs", False, True)
    assert "ben@school.example" in event.guests, "with its guest"
    invited = case.invited()
    assert (list(invited) == ["ben@school.example"]) if invited is not None else said, \
        "guests are invited, or the person is told that they weren't"
    assert await diary.events(case.access, last, last + timedelta(days=1)) == [], "only what is in the time asked for"
    mine, other = await diary.busy(case.access, case.account, [case.account, case.colleague], first, last)
    assert mine.times == [(start, start + timedelta(hours=1))], "their own busy times"
    assert other.unknown, "a calendar that can't be seen is unknown, not free"
