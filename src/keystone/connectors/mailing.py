"""`search_mail`, `read_mail` and `draft_mail`: what an agent does with the person's own mail. It reads and writes
drafts; there is no tool that sends."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Annotated, Any, cast

from langchain_core.tools import BaseTool
from pydantic import Field, ValidationError

from keystone.agents.unattended import unattended
from keystone.connectors.protocols import MailBox, MailQuery
from keystone.connectors.when import own_time, span
from keystone.connectors.writing import Writing, not_drafted
from keystone.core.clock import own_zone
from keystone.core.connectors import (
    Answered,
    Attached,
    Connection,
    ConnectorError,
    Mail,
    MailContent,
    MailHead,
    Person,
    unique,
)
from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.references import find_result, resolve
from keystone.core.results import ListInfo
from keystone.core.run import RunContext, current
from keystone.core.tooling import Runtime, own_tool
from keystone.core.words import phrase
from keystone.tools import DRAFT_MAIL, READ_MAIL, SEARCH_MAIL
from keystone.verify.typed import Quoted

if TYPE_CHECKING:
    from keystone.connectors.book import Connectors

Account = Annotated[str | None, Field(description=(
    "which of the person's accounts, by its address; leave it out for the only one"))]
ANSWERS_TO = phrase("It asks for answers to {to}, not to {sender} who wrote it.")
PLAIN_FILES = "application/octet-stream"


def place_of(account: str, id: str) -> str:
    """How a mail is named that no result holds yet (`read_mail` takes it)."""
    return f"{account}#{id}"


def _row(ctx: RunContext, connection: Connection, mail: MailHead) -> dict[str, Any]:
    zone, alone = own_zone(ctx), unattended(ctx)
    about = {"for_this_run": place_of(connection.account, mail.id) in alone.about} if alone and alone.about else {}
    return {"from": mail.sender.address, "from_name": mail.sender.name or None, "to": [p.address for p in mail.to],
            **({"cc": [p.address for p in mail.cc]} if mail.cc else {}), "subject": mail.subject,
            "at": own_time(mail.at, zone) if mail.at else None, "unread": mail.unread, **about, "id": mail.id,
            "account": connection.account}


def mail_tools(connectors: Connectors) -> list[BaseTool]:
    return [make(connectors) for make in (_search, _read, _draft)]


def _search(connectors: Connectors) -> BaseTool:
    async def search_mail(
            runtime: Runtime,
            words: Annotated[str, Field(description="words that stand in the mail; leave out for the newest")] = "",
            person: Annotated[str, Field(description="who it is from (with `sent`: whom it went to), by address or "
                                                     "name")] = "",
            when: Annotated[str | None, Field(description="the days, as the person said it: today, last week, since 3 "
                                                          "May")] = None,
            unread: Annotated[bool, Field(description="only what isn't read yet")] = False,
            sent: Annotated[bool, Field(description="look in what the person sent, not in their inbox")] = False,
            account: Account = None) -> tuple[str, dict[str, Any]]:
        ctx, most = current(runtime), connectors.config.reading.mails
        try:
            since, until = span(ctx, when, ahead=False) if when else (None, None)
            query = MailQuery(words=words, person=person, since=since, until=until, unread=unread, sent=sent,
                              limit=most)
            boxes = await connectors.offering(ctx.principal, "mail", account)
            found, missing = await _found(connectors, boxes, query)
        except KeystoneError as exc:
            return refused(f"Can't look: {exc.advice}")
        found.sort(key=lambda f: f[1].at.timestamp() if f[1].at else 0, reverse=True)
        rows = [_row(ctx, c, h) | {"preview": h.preview} for c, h in found[:most]]
        asked = {k: v for k, v in (("words", words), ("person", person), ("when", when), ("unread", unread),
                                   ("sent", sent), ("account", account)) if v}
        full = len(found) >= most
        result = hold(ctx, {"mails": rows}, kind="mail", source=SEARCH_MAIL, args=asked, units={"mails.at": "datetime"},
                      lists={"mails": ListInfo(returned=len(rows), total=None if full else len(rows), truncated=full)},
                      caveats=missing)
        return view_of(ctx, result, note=f"Previews only. Read one in full with {READ_MAIL}, by its place: "
                                         f"{result.id}.mails[0].{_this_run(result.id, rows)}" if rows else
                       "No mail was found.")

    return own_tool(search_mail, holds=True,
                    description="Look for mails in the person's own mailbox, the newest first.")


def _this_run(held: str, rows: Sequence[dict[str, Any]]) -> str:
    """For a run that new mail set off: which of these it is about."""
    if not rows or "for_this_run" not in rows[0]:
        return ""
    about = ", ".join(f"{held}.mails[{n}]" for n, row in enumerate(rows) if row["for_this_run"])
    return (f" This run is about {about or 'none of these'} only. The others were there before, or are not what the "
            "person wants to hear of: leave them out of what you tell.")


async def _found(connectors: Connectors, boxes: Sequence[Connection], query: MailQuery
                 ) -> tuple[list[tuple[Connection, MailHead]], list[str]]:
    """What is in each mailbox, and which of them couldn't be looked in. When none could, it raises."""
    found: list[tuple[Connection, MailHead]] = []
    missing: list[str] = []
    for box in boxes:
        try:
            heads = await connectors.reading(box, lambda it, access: cast(MailBox, it).search(access, query))
        except ConnectorError as exc:
            if len(missing) == len(boxes) - 1:
                raise
            missing.append(f"{box.account} was not looked in: {exc.message}.")
        else:
            found += [(box, h) for h in heads]
    return found, missing


def _named_mail(ctx: RunContext, ref: str) -> tuple[str, str]:
    """The account and id of a mail that was found or read, or that a standing agent was told of."""
    told = re.fullmatch(r"\{?([^\s#{}]+@[^\s#{}]+)#([^\s{}]+)\}?", ref.strip())
    if told is not None:
        return told.group(1), told.group(2)
    found = resolve(ref, ctx.results)
    value = found.value if found is not None and found.result.kind == "mail" else None
    if isinstance(value, dict) and len(value.get("mails", ())) == 1:
        value = value["mails"][0]
    if not isinstance(value, dict) or not value.get("id"):
        raise ConnectorError(f"'{ref}' is no mail that was found", fix="name one by its place, as mail1.mails[0]")
    return str(value["account"]), str(value["id"])


async def _whole(connectors: Connectors, ctx: RunContext, ref: str) -> tuple[Connection, Mail]:
    account, id = _named_mail(ctx, ref)
    [connection] = await connectors.offering(ctx.principal, "mail", account)
    return connection, await connectors.reading(connection, lambda box, access: cast(MailBox, box).read(access, id))


def _read(connectors: Connectors) -> BaseTool:
    async def read_mail(
            mail: Annotated[str, Field(description="which one, by its place: mail1.mails[0]")], runtime: Runtime
            ) -> tuple[str, dict[str, Any]]:
        ctx, most = current(runtime), connectors.config.reading.body_chars
        try:
            connection, found = await _whole(connectors, ctx, mail)
        except KeystoneError as exc:
            return refused(f"Can't read it: {exc.advice}")
        cut = found.cut or len(found.body) > most
        answers = [p.address for p in found.reply_to if p.address != found.sender.address]
        result = hold(ctx, {**_row(ctx, connection, found), **({"answers_go_to": answers} if answers else {}),
                            "attachments": found.attachments, "body": found.body[:most]},
                      kind="mail", source=READ_MAIL, args={"mail": mail}, units={"at": "datetime"},
                      caveats=["The mail is longer than what was read."] if cut else [])
        return view_of(ctx, result, note="Its attachments are named, not read." if found.attachments else "")

    return own_tool(read_mail, holds=True,
                    description="Read one of the mails that were found, in full. It stays unread in the mailbox.")


def _addressed(mail: Mail, account: str, to_all: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Whom an answer goes to: who asks for answers, else who wrote it; with `to_all` everybody it went to as well. Of
    a mail the person sent themselves, those it went to."""
    own = account.casefold()
    mine = mail.sender.address.casefold() == own

    def others(people: Sequence[Person]) -> list[str]:
        return [p.address for p in people if p.address.casefold() != own]

    to = unique(others(mail.to if mine else mail.reply_to or [mail.sender]))
    rest = unique(others([*mail.to, *mail.cc])) if to_all else ()
    return to, tuple(p for p in rest if p.casefold() not in {t.casefold() for t in to})


def _answered(mail: Mail) -> Answered:
    return Answered(id=mail.id, subject=mail.subject, message_id=mail.message_id, thread=mail.thread,
                    references=tuple(mail.references[-20:]))


def _again(subject: str) -> str:
    return subject if subject.casefold().startswith("re:") else f"Re: {subject}"


def _files(connectors: Connectors, ctx: RunContext, refs: Sequence[str]) -> tuple[Attached, ...]:
    """The files of artifacts made in this chat."""
    store, found = connectors.keystone.artifacts.store, []
    for ref in refs:
        held = find_result(ref, ctx.results)
        if held is None or held[0].kind != "artifact" or ctx.thread_id is None:
            raise ConnectorError(f"'{ref}' is no file made in this chat", fix="make it first, then name it as art1")
        about = store.find(ctx.thread_id, str(held[0].args["artifact"]))
        found += [connectors.outbox.attached(ctx.thread_id, about.id, f.name, f.media_type or PLAIN_FILES)
                  for f in about.files]
    return tuple(found)


def _draft(connectors: Connectors) -> BaseTool:
    async def draft_mail(
            body: Annotated[str, Field(description=(
                "the whole text, plain, with greeting and close, as the person would write it. Figures and names from "
                "results as references in braces. It speaks for the person: say and promise in it only what they told "
                "you or what you read, never that something was noted, done or arranged"))],
            runtime: Runtime,
            answers: Annotated[str | None, Field(description=(
                "the mail it answers, by its place: mail1.mails[0] or mail2. It then goes to who wrote it"))] = None,
            to_all: Annotated[bool, Field(description="answer everybody who had that mail")] = False,
            to: Annotated[list[str] | None, Field(description=(
                "addresses the person gave, exactly as written. Never guess one: leave it out when they gave none"
            ))] = None,
            cc: Annotated[list[str] | None, Field(description="likewise, for a copy")] = None,
            subject: Annotated[str | None, Field(description="for a new mail; an answer keeps its own")] = None,
            attachments: Annotated[list[str] | None, Field(description="files made in this chat, as art1")] = None,
            revises: Annotated[str | None, Field(description=(
                "a draft of this chat to write anew, as dr1: give the whole text; what you leave out stays"))] = None,
            account: Account = None, quoted_from: Quoted = None) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        try:
            work = Writing(connectors, ctx, runtime, DRAFT_MAIL)
            earlier, before = await work.earlier(revises, MailContent)
            mail: Mail | None = None
            if answers is not None:
                connection, mail = await _whole(connectors, ctx, answers)
            elif earlier is not None:
                connection = await connectors.accounts.get(earlier.owner, earlier.connection)
            else:
                connection = (await connectors.offering(ctx.principal, "mail", account))[0]
            connectors.can_send(connection)
            work.may_type(quoted_from, *([mail.body, mail.subject] if mail else []),
                          *([before.body, before.subject] if before else []))
            goes_to, copies = _addressed(mail, connection.account, to_all) if mail else ((), ())
            thread = [*goes_to, *copies, *(earlier.known if earlier else ())]
            if mail and mail.reply_to and mail.sender.address.casefold() not in {p.casefold() for p in goes_to}:
                work.notes.append(ctx.display.say(ANSWERS_TO, to=", ".join(goes_to), sender=mail.sender.address))
            named = work.people(to or [], thread), work.people(cc or [], thread)
            start = before or MailContent()
            content = MailContent(
                to=unique((*goes_to, *named[0])) or start.to, cc=unique((*copies, *named[1])) or start.cc,
                subject=work.words("subject", subject) if subject and not mail else
                _again(mail.subject) if mail else start.subject,
                body=work.words("body", body), answers=_answered(mail) if mail else start.answers,
                attachments=_files(connectors, ctx, attachments) if attachments is not None else start.attachments)
            if not content.subject:
                raise ConnectorError("a new mail needs a subject")
            return await work.keep(connection, content, earlier)
        except (KeystoneError, ValidationError) as exc:
            return not_drafted(exc)

    return own_tool(draft_mail, holds=True, description=(
        "Write a mail for the person: they look at it, change it and send it. You can't send. Write one when they ask "
        "for a mail or an answer. To answer somebody, look for their mail first and name it in `answers`: that is whom "
        "it goes to."))
