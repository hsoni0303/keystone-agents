"""What every draft of an agent is held to: whom it may go to, what it may state, and where it is kept."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from keystone.connectors.sending import rewritten
from keystone.core.addresses import GivenAddresses, safe_text
from keystone.core.connectors import (
    Connection,
    ConnectorError,
    Content,
    Draft,
    MailContent,
    address_of,
    mail_addresses,
    title_of,
    unique,
)
from keystone.core.errors import KeystoneError
from keystone.core.holding import hold, refused, view_of
from keystone.core.references import BRACED, find_result, resolve, strings
from keystone.core.render import render
from keystone.core.run import RunContext
from keystone.core.state import person_words
from keystone.core.tooling import messages_of, problems_said
from keystone.core.words import phrase
from keystone.tools import SEARCH_MAIL
from keystone.verify.leaving import settled
from keystone.verify.numbers import given_numbers
from keystone.verify.typed import Quoted, allowed_numbers

if TYPE_CHECKING:
    from keystone.connectors.book import Connectors

DRAFTED = ("A draft: nothing was sent. It is shown to the person with your answer, and only they send it. Say in a few "
           "words what it is and that it waits for them; never that it was sent or that anybody was told.")

NOT_NAMED = phrase("Nobody named {}: pick them if they are right.")


@dataclass
class Writing:
    """One draft of an agent, being written. `runtime`: the call's own."""

    connectors: Connectors
    ctx: RunContext
    runtime: Any
    tool: str
    typed: set[float] = field(default_factory=set)
    """The figures it may type."""
    refs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    suggested: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.ctx.incognito or not self.ctx.thread_id:
            raise ConnectorError("nothing is kept from this chat, so no draft either", fix="give the text in the "
                                 "answer")
        said = person_words(self.ctx, messages_of(self.runtime))
        self.named = {a.casefold() for text in said for a in mail_addresses(text)}
        """The addresses the person wrote."""

    def may_type(self, quoted_from: Quoted, *texts: str) -> None:
        """The person's own figures, those of what it quotes, and those of `texts`."""
        self.typed = allowed_numbers(self.ctx, messages_of(self.runtime), (), quoted_from)
        self.typed |= {n for text in texts for n in given_numbers(text, self.ctx.display)}

    def words(self, what: str, text: str) -> str:
        """A text with its references filled in. It leaves this place, so every figure and link in it has a source."""
        text, wrong = settled(text, self.ctx, self.typed, self.refs)
        if wrong:
            raise ConnectorError("; ".join(wrong).replace(" is typed", f" is typed in the {what}"),
                                 fix="a number that stands in what you quote: name that in `quoted_from`")
        shown = render(text, self.ctx.results, self.ctx.display)
        if shown.unresolved:
            raise ConnectorError(f"{{{shown.unresolved[0]}}} in the {what} names no figure or text that is held")
        self.refs += BRACED.findall(text)
        if lost := safe_text(shown.text, GivenAddresses(self.ctx, messages_of(self.runtime)))[1]:
            raise ConnectorError(f"nobody gave the address {lost[0][:200]} in the {what}", fix="leave it out")
        return shown.text.strip()

    def people(self, asked: Iterable[str], known: Sequence[str] = ()) -> tuple[str, ...]:
        """Those of `asked` that the person named, or that are among `known`. One that was only read somewhere is put
        aside for the person to pick; one that stands nowhere is refused."""
        found, known_here = [], self.named | {k.casefold() for k in known}
        for text in asked:
            held = resolve(text, self.ctx.results)
            said = text if held is None else str(held.value).strip()
            if held is not None and mail_addresses(said) != [said]:  # it may be a stranger's words: not repeated
                raise ConnectorError(f"'{text}' holds no mail address", fix="name the place of one")
            address = address_of(said)
            if address.casefold() in known_here:
                found.append(address)
            elif held is not None or self._read(address):
                self.suggested.append(address)
            else:
                raise ConnectorError(f"nobody gave the address {address}", fix=(
                    "never guess one: leave the person out, and ask who is meant"))
        return unique(found)

    def _read(self, address: str) -> bool:
        return any(address.casefold() in map(str.casefold, mail_addresses(text))
                   for r in self.ctx.results.all() if r.is_source for text in strings(r.value))

    async def keep(self, connection: Connection, content: Content, earlier: Draft | None) -> tuple[str, dict[str, Any]]:
        """Kept for the person, and held for the run."""
        if self.suggested:
            self.notes.append(self.ctx.display.say(NOT_NAMED, ', '.join(unique(self.suggested))))
        outbox = self.connectors.outbox
        if earlier is not None:
            made = await outbox.change(self.ctx.principal, earlier.id, lambda now: rewritten(
                now, content, self.notes, self.suggested, self.connectors.config.sending))
        else:
            id = "d" + self.ctx.key_of(self.runtime.tool_call_id)
            await self._no_second(id, content)
            made = await outbox.add(Draft(
                id=id, owner=self.ctx.principal.hashed_id(), connection=connection.id,
                generation=connection.generation, account=connection.account, content=content, known=content.people,
                notes=tuple(self.notes), suggested=unique(self.suggested), thread=self.ctx.thread_id,
                run_id=self.ctx.run_id))
        return self._shown(made)

    async def _no_second(self, id: str, content: Content) -> None:
        """A draft written anew without saying so would leave the person with two, and both could go out."""
        for one in await self.connectors.outbox.page(self.ctx.principal):
            if one.id != id and one.thread == self.ctx.thread_id and one.state == "draft" and (
                    _purpose(one.content) == _purpose(content)):
                place = next((r.id for r in self.ctx.results.all("draft") if r.args["draft"] == one.id), "its place")
                raise ConnectorError(f"“{title_of(content)}” to the same people is drafted already, and waits", fix=(
                    f"to change it, call again with revises={place}"))

    def _shown(self, made: Draft) -> tuple[str, dict[str, Any]]:
        title = title_of(made.content)
        result = hold(self.ctx, {"title": title, "kind": made.content.kind, "from": made.account,
                                 "goes_to": list(made.content.people)}, kind="draft", source=self.tool, lists={},
                      derived_from=self.refs, args={"draft": made.id, "run": self.ctx.run_id})
        self.ctx.emit("draft.made", draft={"id": made.id, "kind": made.content.kind, "title": title, "ref": result.id})
        nobody = "" if made.content.people or made.content.kind == "event" else (
            f" It goes to nobody yet. If somebody wrote and this answers them, look for their mail with {SEARCH_MAIL} "
            f"and draft it again with `answers` and revises={result.id}. Otherwise say that the person puts them in.")
        return view_of(self.ctx, result, note=" ".join([DRAFTED + nobody, *self.notes]))

    async def earlier[C: Content](self, ref: str | None, kind: type[C]) -> tuple[Draft | None, C | None]:
        """The draft of this chat that is written anew, as it stands, and what is in it."""
        if ref is None:
            return None, None
        found = find_result(ref, self.ctx.results)
        if found is None or found[0].kind != "draft":
            raise ConnectorError(f"'{ref}' is no draft of this chat", fix="name one as dr1")
        draft = await self.connectors.outbox.get(self.ctx.principal, str(found[0].args["draft"]))
        if not isinstance(draft.content, kind):
            raise ConnectorError(f"{ref} is a draft of {'a mail' if draft.content.kind == 'mail' else 'an event'}")
        return draft, draft.content


def not_drafted(exc: KeystoneError | ValidationError) -> tuple[str, dict[str, Any]]:
    """What the agent is told when it can't be written so."""
    return refused(f"Not drafted: {exc.advice if isinstance(exc, KeystoneError) else problems_said(exc, 'it')}")


def _purpose(content: Content) -> tuple[object, ...]:
    """What two drafts have in common when the second is the first in other words."""
    if isinstance(content, MailContent):
        answered = content.answers.id if content.answers else None
        return "mail", answered, content.subject, frozenset(p.casefold() for p in content.people)
    return "event", content.title, content.start
