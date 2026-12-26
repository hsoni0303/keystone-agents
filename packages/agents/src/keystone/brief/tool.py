"""`morning_brief`: a person switches their brief on, off, or to another time by saying so in a chat."""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING, Annotated, Any, Literal

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.holding import Shown, hold, refused, view_of
from keystone.core.principal import Principal
from keystone.core.question import NO_SAID, YES_SAID, agreed, without_yes
from keystone.core.run import current
from keystone.core.standing import Schedule
from keystone.core.tooling import Runtime, own_tool
from keystone.core.words import phrase
from keystone.tools import MORNING_BRIEF

if TYPE_CHECKING:
    from keystone.brief.book import Briefs, Kept

SWITCH_ON = phrase("Shall a brief come {when}? It has: {sections}.")
CHANGE = phrase("Shall your brief come {when} from now on?")
SWITCH_OFF = phrase("Shall your brief not come any more?")


def brief_tool(briefs: Briefs) -> BaseTool:
    async def stands(person: Principal, kept: Kept) -> str:
        zone = await briefs.timetable.zone(person)
        return Schedule(every=kept.every, at=(kept.at,), timezone=zone.key).words(briefs.keystone.display)

    async def morning_brief(
            runtime: Runtime,
            on: Annotated[bool | None, Field(description=(
                "true: it comes from now on, or at another time; false: it stops; leave it out to see how it is now"
            ))] = None,
            at: Annotated[str | None, Field(description=(
                "the time of day the person named, as 08:45; leave it out when they named none"))] = None,
            every: Annotated[Literal["day", "workday"] | None, Field(description="which days, if they said so")] = None,
    ) -> Shown:
        ctx = current(runtime)
        if not briefs:
            return refused("There are no briefs here. Say so.")
        if ctx.frame.depth > 0:
            return refused("Only the agent the person talks to changes their brief.")
        try:
            wish = {k: v for k, v in (("at", time.fromisoformat(at.zfill(5)) if at else None), ("every", every)) if v}
        except ValueError:
            return refused(f"'{at}' is no time of day. Write it as 08:45.")
        display, person = ctx.display, ctx.principal
        try:
            kept, _ = await briefs.of(person)
            wanted = (kept or briefs.first()).model_copy(update=wish)
            if on is False and kept is not None:
                question = display.say(SWITCH_OFF)
            elif on and wanted != kept:
                sections = [title for name, title in briefs.config.named(display).items() if name not in wanted.without]
                question = display.say(CHANGE if kept else SWITCH_ON, when=await stands(person, wanted),
                                       sections=", ".join(sections))
            else:
                question = ""
            if question:
                agrees, said = agreed(ctx, question, YES_SAID, NO_SAID, themselves=True)
                if not agrees:
                    return refused(f"Nothing was changed. {without_yes(said, NO_SAID)}")
                await (briefs.want(person, wish) if on else briefs.stop(person))
            kept, next_at = await briefs.of(person)
        except KeystoneError as exc:
            return refused(f"Not changed: {exc.advice}")
        found: dict[str, Any] = {"comes": kept is not None}
        if kept is not None:
            found |= {"when": await stands(person, kept), "next_at": next_at.isoformat() if next_at else None,
                      "sections": list(briefs.config.named(display).values())}
        note = "Changed, on the person's yes." if question else "Nothing changed: this is how it is."
        return view_of(ctx, hold(ctx, found, source=MORNING_BRIEF, units={"next_at": "date"}), note=note)

    return own_tool(morning_brief, holds=True, needs_person=True, description=(
        "The person's brief: one message each morning with what waits for them, what is due and what happened. Switch "
        "it on or off or set its time when they ask for a daily overview, summary or brief, or see whether it comes. "
        "They are asked to confirm it. It is no standing agent: propose none for this."))
