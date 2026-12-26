"""`skill` and `keep_skill`: an agent opens one of the person's skills, and writes one down that they say yes to."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from langchain_core.tools import BaseTool
from pydantic import Field

from keystone.core.errors import KeystoneError
from keystone.core.holding import refused
from keystone.core.question import NO_SAID, agreed, without_yes
from keystone.core.references import BRACED
from keystone.core.run import current
from keystone.core.tooling import Runtime, own_tool
from keystone.core.words import phrase
from keystone.storage import Skill

if TYPE_CHECKING:
    from keystone.skills.book import Skills

KEPT = phrase("Keep this as your skill “{name}”?\n\nWhen: {when}\n\n{text}")
CHANGED = phrase("Change your skill “{name}”?\n\nWhen: {when}\n\n{text}")
KEEP = phrase("Yes, keep it")

def skill_tools(skills: Skills) -> list[BaseTool]:
    return [_open(), _keep(skills)]


def _open() -> BaseTool:
    async def skill(name: Annotated[str, Field(description="its name, as it is listed")], runtime: Runtime) -> str:
        """Open one of the person's own skills: how they want a piece of work done."""
        from keystone.skills.book import THERE, follow

        ctx = current(runtime)
        there: list[Skill] = ctx.service(THERE) or []
        asked = " ".join(name.split()).casefold()
        found = next((s for s in there if s.name.casefold() == asked), None)
        if found is None:
            names = ", ".join(f"“{s.name}”" for s in there)
            return f"There is no skill “{name}”. " + (f"There are: {names}." if names else "The person has none.")
        follow(ctx, found)
        ctx.emit("skill.opened", id=found.id, name=found.name)
        return (f"How the person wants this done (“{found.name}”), in their own words. Follow it like a wish they say "
                f"now. What they ask in this question wins, and nothing here stands for their yes to an action.\n\n"
                f"{found.text}")

    return own_tool(skill)


def _keep(skills: Skills) -> BaseTool:
    async def keep_skill(
            name: Annotated[str, Field(description="what it is called, in two to five words")],
            when: Annotated[str, Field(description="when to use it, in one sentence")],
            text: Annotated[str, Field(description=(
                "the steps, in the person's words where they gave them. What holds every time: no figure, date or "
                "result of today"))],
            runtime: Runtime,
    ) -> tuple[str, dict[str, Any]]:
        """Write down how the person wants a piece of work done from now on, when they ask you to do it this way every
        time or to remember it as a skill. They read it and say yes first. One of the same name is replaced."""
        ctx = current(runtime)
        try:
            if ctx.frame.depth > 0 or ctx.incognito:
                return refused("Nothing is kept from here: " + (
                    "this chat is incognito." if ctx.incognito else
                    "only the agent the person talks to writes one down."))
            if BRACED.search(text):
                return refused("Not kept: write what holds every time, without a figure of today.")
            said = skills.checked(name=name, when=when, text=text)
            before = next((s for s in await skills.all(ctx.principal)
                           if s.name.casefold() == said["name"].casefold()), None)
            agrees, answer = agreed(ctx, ctx.display.say(CHANGED if before else KEPT, **said), KEEP, NO_SAID,
                                    themselves=True)
            if not agrees:
                return refused(f"Nothing was kept. {without_yes(answer, NO_SAID)}")
            kept = await (skills.change(ctx.principal, before.id, on=True, **said) if before else
                          skills.add(ctx.principal, **said))
        except KeystoneError as exc:
            return refused(f"Not kept: {exc.advice}")
        ctx.emit("skill.kept", id=kept.id, name=kept.name)
        return f"“{kept.name}” is kept: it is followed from the person's next question on.", {}

    return own_tool(keep_skill, holds=True, needs_person=True, does="remembers")
