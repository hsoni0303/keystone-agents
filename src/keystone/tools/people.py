"""`ask_user`: ask the person, with options and a free-text answer. At the top of a team it pauses the run (a
LangGraph interrupt, resumed with the answer); inside a team the call waits on its own mailbox while the rest of
the team carries on, and goes ahead on its stated assumption if no answer comes."""

from __future__ import annotations

from langchain_core.tools import BaseTool

from keystone.core.addresses import GivenAddresses, safe_data
from keystone.core.question import asked, wait_for
from keystone.core.run import current
from keystone.core.state import QUESTIONS, SETTLED
from keystone.core.tooling import Runtime, messages_of, own_tool
from keystone.tools.meta import register_tool


@register_tool("ask_user")
def ask_user_tool(wait_seconds: float = 300.0) -> BaseTool:
    async def ask_user(question: str, runtime: Runtime, options: list[str] | None = None,
                       assumption: str | None = None) -> str:
        """Ask the person when the question can't be answered well without them (which of several things they
        mean, a choice only they can make). Give options when you can, and the assumption you'd go ahead on."""
        ctx = current(runtime)
        given = GivenAddresses(ctx, messages_of(runtime))
        shown = safe_data({"question": question, "options": options or [], "assumption": assumption}, given)
        payload = asked(ctx, **shown)
        if ctx.frame.depth == 0:
            return f"The person answered: {wait_for(payload)}"
        waiting = dict(payload)
        ctx.services.setdefault(QUESTIONS, []).append(waiting)
        answers = await ctx.mailbox.wait(ctx.frame.call_id, wait_seconds)
        waiting["seen"] = True  # nobody needs to answer it any more
        if answers:
            ctx.services.setdefault(SETTLED, []).extend(a.text for a in answers if a.from_person)
            return f"The person answered: {' / '.join(a.text for a in answers)}"
        return (f"No answer came. Go ahead on your assumption ({assumption}) and say so."
                if assumption else "No answer came. Go ahead on the most likely reading and say which you took.")

    return own_tool(ask_user, needs_person=True)
