"""New mail as a reason for a standing agent to run. Code looks for it, at the times its person agreed to; where they
said what matters to them, one short model call with no tools sorts what came. Nothing a mail says reaches the words
that tell the agent why it runs: they name its number and place only."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Annotated, Any, cast

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.connectors.mailing import Account, place_of
from keystone.connectors.protocols import MailBox
from keystone.core.connectors import ConnectorError, MailHead
from keystone.core.display import DEFAULT_DISPLAY, Display
from keystone.core.errors import KeystoneError
from keystone.core.fencing import FENCE_RULE, fence
from keystone.core.holding import refused
from keystone.core.principal import Principal
from keystone.core.references import BRACED
from keystone.core.run import RunContext, current
from keystone.core.standing import StandingAgent
from keystone.core.tokens import THINK
from keystone.core.tooling import Runtime, own_tool
from keystone.core.words import phrase
from keystone.models import calls_for
from keystone.standing import Cause, Look, Schedule, Seen, Standing, Trigger, kept_trigger, proposed
from keystone.tools import READ_MAIL, SEARCH_MAIL, WATCH_MAIL

if TYPE_CHECKING:
    from keystone.connectors.book import Connectors

log = logging.getLogger(__name__)
QUARTER = Schedule(every="minutes", minutes=15)
NAMED = 10
"""Mails one run is told of by their place; of more it is told how many."""
COMES, FROM = phrase("when mail comes to {}"), phrase("from {}")
WITH, MATTERS = phrase("with “{}” in it"), phrase("that matters: {}")
LOOKED = phrase("{said}, looked at {when}")
ONE_CAME, SOME_CAME = phrase("A new mail came to {account}."), phrase("{n} new mails came to {account}.")
CHANGED = phrase("{} was changed, so what came since the last look can't be told from what was there.")
SORT = f"""You sort a person's new mail. They said what matters to them. You are shown each mail's number, sender, \
subject and first words. Reply with the numbers of those that matter, separated by commas, or with: none. Reply with \
nothing else. When you are not sure whether one matters, name it.

{FENCE_RULE}"""


class MailTrigger(Trigger):
    """New mail comes in. `sender`: part of an address or name; `containing`: words that all stand in its subject or
    start; `matters`: what its person wants to know of, in their words."""

    kind = "new_mail"
    account: str
    sender: str = ""
    containing: str = ""
    matters: str = ""
    look: Schedule = QUARTER

    def words(self, display: Display = DEFAULT_DISPLAY) -> str:
        said = [display.say(COMES, self.account)]
        said += [display.say(FROM, self.sender)] if self.sender else []
        said += [display.say(WITH, self.containing)] if self.containing else []
        said += [display.say(MATTERS, self.matters.rstrip("."))] if self.matters else []
        return display.say(LOOKED, said=" ".join(said), when=self.look.words(display))

    def every(self) -> Schedule:
        return self.look

    async def check(self, look: Look) -> Seen:
        connectors: Connectors | None = look.services.get("connectors")
        if connectors is None or look.person is None:
            raise ConnectorError("no mailbox can be connected here")
        person = await look.person()
        [box] = await connectors.offering(person, "mail", self.account)
        before = look.seen if look.seen.get("mailbox") == [box.id, box.generation] else {}
        news = await connectors.reading(box, lambda it, access: cast(MailBox, it).news(access, before.get("mark")))
        seen = Seen(next_at=look.next(self.look), seen={"mark": news.mark, "mailbox": [box.id, box.generation]})
        if news.missed:
            return seen.model_copy(update={"fired": Cause(kind=self.kind, words=look.display.say(CHANGED, self.account),
                hint=f"Look with {SEARCH_MAIL} at what isn't read.")})
        found = [h for h in news.mails if self._asked_for(h, box.account)]
        if found and self.matters:
            found = await sorted_out(connectors, person, self.matters, found)
        return seen.model_copy(update={"fired": self._cause(found, box.account, look.display)}) if found else seen

    def _asked_for(self, mail: MailHead, own: str) -> bool:
        who = f"{mail.sender.address} {mail.sender.name}".casefold()
        text = f"{mail.subject} {mail.preview}".casefold()
        return (mail.sender.address.casefold() != own.casefold() and self.sender.casefold() in who
                and all(w in text for w in self.containing.casefold().split()))

    def _cause(self, found: Sequence[MailHead], account: str, display: Display) -> Cause:
        came = ONE_CAME if len(found) == 1 else SOME_CAME
        places = [place_of(account, h.id) for h in found]
        first = ", ".join(places[:NAMED])
        more = f"; {len(found) - NAMED} more came" if len(found) > NAMED else ""
        return Cause(kind=self.kind, words=display.say(came, n=len(found), account=self.account), facts={
            "what": self.account, "new": len(found)}, about=places, hint=(
                f"It is only about that: read with {READ_MAIL}, by these places: {first}{more}. Whatever else is in "
                "the mailbox was there before, and is not told again."))


async def sorted_out(connectors: Connectors, person: Principal, matters: str, mails: Sequence[MailHead]
                     ) -> list[MailHead]:
    """Those that matter. A call that fails leaves the look undone, so they are looked at again; an answer that makes
    no sense lets them all through: better one too many than one that nobody hears of."""
    models, name = connectors.keystone.models, connectors.config.sort_model
    shown = [{"number": n, "from": h.sender.address, "name": h.sender.name, "subject": h.subject[:200],
              "start": h.preview} for n, h in enumerate(mails, 1)]
    asked = f"What matters to the person: {matters}\n\n" + fence(
        "\n".join(json.dumps(one, ensure_ascii=False) for one in shown), "new mail", "mail")
    calls, model = replace(calls_for(models, name), priority="background"), models.get(name, "low")
    reply = await calls.ask(lambda: model.ainvoke([SystemMessage(SORT), HumanMessage(asked)]), person=person.user_id)
    said = THINK.sub("", str(reply.text)).strip().casefold()
    if said.strip(" .:\"'`*") == "none":
        return []
    if not re.fullmatch(r"[\d\s,.]+", said):
        log.warning("new mail could not be sorted: the model's answer is no list of numbers")
        return list(mails)
    numbers = {int(n) for n in re.findall(r"\d+", said)}
    return [h for n, h in enumerate(mails, 1) if n in numbers]


def watch_tool(connectors: Connectors) -> BaseTool:
    async def watch_mail(
            name: Annotated[str, Field(description="a short name for it")],
            goal: Annotated[str, Field(description=(
                "what is done with the mail that just came, each time, written as a task that says all it needs: Say "
                "who wrote and what they want. Which mail counts is not said here"))],
            runtime: Runtime,
            sender: Annotated[str, Field(description="only from whom: part of an address or a name")] = "",
            words: Annotated[str, Field(description="only with all these words in the subject or the start")] = "",
            matters: Annotated[str, Field(description=(
                "which mail counts, in a few words, where sender and words can't tell: a customer asks for their money "
                "back"))] = "",
            minutes: Annotated[int, Field(ge=1, le=1440, description="how often to look")] = 15,
            revises: Annotated[str | None, Field(description=(
                "a proposal of this chat to change, as sta1: say all of it anew"))] = None,
            account: Account = None) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        standing: Standing | None = connectors.keystone.services.get("standing")
        try:
            if standing is None:
                raise ConnectorError("nothing runs by itself here")
            if BRACED.search(goal):
                raise ConnectorError("the goal is read without this chat, so it can't name what is held here")
            box = (await connectors.offering(ctx.principal, "mail", account))[0]
            trigger = MailTrigger(account=box.account, sender=sender.strip(), containing=" ".join(words.split()),
                                  matters=" ".join(matters.split())[:500],
                                  look=Schedule(every="minutes", minutes=minutes))
            said: dict[str, Any] = {"name": name, "goal": goal.strip(), "trigger": kept_trigger(trigger)}
            waits = await _waiting(standing, ctx, said["trigger"], revises)
            made = await standing.edit(ctx.principal, waits.id, said) if waits is not None else \
                await standing.propose(ctx.principal, {
                    **said, "entry": str(ctx.service("entry")), "tell": "always"}, asked_in=ctx.thread_id)
        except KeystoneError as exc:
            return refused(f"Not proposed: {exc.advice}")
        return proposed(ctx, made, standing.words(made), WATCH_MAIL)

    return own_tool(watch_mail, holds=True, needs_person=True, does="arranges",
                    description="Propose to be there when certain mail comes: use it when the person asks to be told "
                                "of new mail. The person confirms it; you can't.")


async def _waiting(standing: Standing, ctx: RunContext, trigger: dict[str, Any], revises: str | None
                   ) -> StandingAgent | None:
    """The proposal that is changed. One mail is watched for once: a second proposal for the same is refused."""
    held = {r.id: str(r.args["standing"]) for r in ctx.results.all("standing")}
    waiting = {a.id: a for a in await standing.page(ctx.principal)
               if a.state == "proposed" and a.kind == trigger["kind"] and a.asked_in == ctx.thread_id}
    if revises is not None:
        named = waiting.get(held.get(revises.strip().strip("{}"), ""))
        if named is None:
            raise ConnectorError(f"'{revises}' is no watch on mail that waits for the person's yes in this chat", fix=(
                "one they confirmed is theirs to change"))
        return named
    for one in waiting.values():
        if all(one.trigger.get(k) == trigger.get(k) for k in ("account", "sender", "containing")):
            place = next((ref for ref, id in held.items() if id == one.id), "its place")
            raise ConnectorError(f"“{one.name}” waits for the person's yes already, for the same mail", fix=(
                f"to change it, call again with revises={place}; if something else matters too, say both in its "
                "`matters` and `goal`"))
    return None
