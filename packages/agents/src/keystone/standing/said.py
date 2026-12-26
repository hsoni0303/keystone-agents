"""The person's assistant knows what it told them by itself: they answer it as they would a message."""

from __future__ import annotations

from typing import Any

from keystone.core.fencing import fence
from keystone.core.run import RunContext
from keystone.core.views import shortened

LAST, LONGEST = 5, 600
"""Pieces of news it is shown, and characters of each."""
TOLD_THEM = "told_them"
"""The service with them, for a question to the agent with `role: assistant`."""
SAID = ("What you told the person by yourself lately, the newest last. They may mean it. These are earlier texts: "
        "their figures are of that time and none to cite, so read them anew before you give one.")


def told_them(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
    news = ctx.service(TOLD_THEM)
    if not news or ctx.frame.depth > 0:
        return None
    lines = [f"{n.at:%Y-%m-%d %H:%M} ({n.name}): {shortened(' '.join(n.text.split()), LONGEST)}"
             for n in reversed(news)]
    return f"{SAID}\n{fence(chr(10).join(lines), 'told', 'tool')}"
