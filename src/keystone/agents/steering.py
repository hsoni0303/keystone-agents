"""Steering: a message sent while a run works reaches the running agent before its next model call. The top agent
gets the person's messages; it can pass them on to a running member (`manage_work` redirect), which gets them the
same way. A message for a member that isn't working (any more) goes to the top agent."""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage

from keystone.core.mailbox import TOP, Letter
from keystone.core.run import RunContext, current
from keystone.core.state import REMINDER_NAME

STEER = "A message from {who} while you work:\n{text}\nTake it into account from here on."


def steer(ctx: RunContext, text: str, call_id: str | None = None) -> Letter | None:
    """Send the person's `text` to a running call (the top agent by default). None when the run is ending."""
    target = call_id if call_id in ctx.running_calls else TOP
    letter = ctx.mailbox.post(target or TOP, text, from_person=True)
    if letter is not None:
        ctx.emit("steer.received", id=letter.id, target=target or None, text=text)
    return letter


class Steering(AgentMiddleware):
    """Delivers this call's mailbox before each model call."""

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        letters = ctx.mailbox.take(ctx.frame.call_id)
        if not letters:
            return None
        ctx.emit("steer.delivered", ids=[letter.id for letter in letters], count=len(letters))
        return {"messages": [HumanMessage(STEER.format(who=self._who(ctx, letter), text=letter.text),
                                          name=REMINDER_NAME) for letter in letters]}

    @staticmethod
    def _who(ctx: RunContext, letter: Letter) -> str:
        return "the person" if letter.from_person or ctx.frame.depth == 0 else "the agent that called you"
