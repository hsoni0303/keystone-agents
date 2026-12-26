"""Keeping something an agent offers to remember: only for the agent the person talks to, only where the person lets
memory learn, and only on their word unless the project says otherwise."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from keystone.core.holding import refused
from keystone.core.question import agreed, without_yes
from keystone.core.run import RunContext
from keystone.core.words import phrase
from keystone.memory.kind import Item, MemoryRefused

if TYPE_CHECKING:
    from keystone.memory.memory import Memory

KEEP, NOT_NOW = phrase("Remember it"), phrase("Not now")


async def offer(memory: Memory, ctx: RunContext, question: str, *, ask: bool, save: Callable[[], Awaitable[Item]],
                kept: str, otherwise: str) -> tuple[str, dict[str, Any]]:
    """What the agent is told: `kept`, or, as a refusal, why it was not and what holds `otherwise`."""
    if ctx.frame.depth > 0:
        return refused("Not kept: only the agent the person talks to can remember something for them.")
    if not await memory.may_learn(ctx):
        return refused(f"Not kept: nothing is remembered in this chat, and the person should know. {otherwise}")
    if ask:
        yes, said = agreed(ctx, question, KEEP, NOT_NOW, themselves=True)
        if not yes:
            return refused(f"It is not kept. {otherwise} {without_yes(said, NOT_NOW)}")
    try:
        item = await save()
    except MemoryRefused as exc:
        return refused(f"Not kept: {exc.advice}")
    text = f"{item.title}: {item.text}" if item.text else item.title
    ctx.emit("memory.saved", kind=item.kind, key=item.id, text=text, before=item.before, source=item.source)
    return kept + (f" It took the place of “{item.before}”: say that too." if item.before else ""), {}
