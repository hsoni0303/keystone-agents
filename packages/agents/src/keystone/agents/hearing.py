"""Rules a person says in the chat: "never delete anything without asking". Such a sentence is no memory, which a
summary can lose. Code finds it, and the kind of rule follows from its words. It can only make things stricter: the
tools it is about ask in this chat from now on, and a click of the person makes it a standing rule."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from typing import TYPE_CHECKING, Any, NamedTuple

from langchain.agents.middleware import AgentMiddleware
from langchain_core.tools import BaseTool

from keystone.core.ruling import May
from keystone.core.run import current
from keystone.core.state import ASKED_BY_AGENT
from keystone.core.tooling import meta_of, writes

if TYPE_CHECKING:
    from keystone.agents.rules import ApprovalRules

ENDS = re.compile(r"(?<=[.!?;])\s+|\n+")
ASK_FIRST = (
    re.compile(r"\b(?:never|don['’]?t|do not|not)\b(?P<what>.+?)\b(?:without|unless|until|before)\b.*?"
               r"\b(?:ask\w*|approv\w*|permission|confirm\w*|check\w*|ok(?:ay)?|(?:my|a) yes)\b", re.I),
    re.compile(r"\b(?:ask|check with|confirm with)\s+(?:me\s+)?(?:first\s+)?(?:before|when|whenever|if)\b(?P<what>.+)",
               re.I))
NEVER = re.compile(r"^\W*(?:please\s+|you (?:must|should|may)\s+)?(?:never|don['’]?t ever|do not ever)\b(?! mind)"
                   r"(?P<what>[^,]+)", re.I)
QUOTED = re.compile(r"^\s*>|[“\"].*[”\"]")
WORD = re.compile(r"[^\W\d_]+")
ALIKE = ({"delete", "remove", "erase"}, {"send", "write"}, {"mail", "email"}, {"change", "edit", "update"},
         {"buy", "order", "purchase"}, {"cancel", "stop"}, {"post", "publish"}, {"event", "meeting", "appointment"})
ANYTHING = {"anything", "something", "any", "it", "them", "things", "stuff"}
ACTS = {"do", "change", "touch", "act", "make"}
LONGEST_SAID = 200


class Heard(NamedTuple):
    said: str
    tool: str
    may: May


def _stem(word: str) -> str:
    """Near enough for a verb or a noun of a tool's name: `mails`, `deleting`."""
    word = word.lower()
    for end in ("ing", "es", "s"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            word = word.removesuffix(end)
            break
    return word.removesuffix("e")


def _meant(word: str) -> set[str]:
    return {_stem(w) for group in ALIKE if word in {_stem(w) for w in group} for w in group} | {word}


def _about(what: str, tools: Collection[str]) -> list[str]:
    """The tools a sentence speaks of: those whose verb it says, narrowed by what it says they act on."""
    raw = [w.lower() for w in WORD.findall(what)]
    said = {m for w in raw for m in _meant(_stem(w))}
    anything = bool(ANYTHING & set(raw))
    if anything and ACTS & set(raw):
        return list(tools)
    found = []
    for name in tools:
        verb, *things = [_stem(w) for w in WORD.findall(name)] or [""]
        if verb in said and (anything or not things or said & set(things)):
            found.append(name)
    return found


def heard(text: str, tools: Collection[str]) -> list[Heard]:
    """The rules a person says about these tools, each with the sentence. What they quote is not said by them."""
    found: dict[str, Heard] = {}
    for sentence in ENDS.split(text):
        if QUOTED.search(sentence):
            continue
        ask = next((m for p in ASK_FIRST if (m := p.search(sentence))), None)
        never = None if ask else NEVER.search(sentence)
        if match := ask or never:
            for tool in _about(match["what"], tools):
                found[tool] = Heard(" ".join(sentence.split())[:LONGEST_SAID], tool, "ask" if ask else "never")
    return list(found.values())


class HearsRules(AgentMiddleware[Any, Any, Any]):
    """Reads each question of the person to the top agent for rules about its team's tools that act
    (`approvals.from_chat`)."""

    def __init__(self, rules: ApprovalRules, tools: Callable[[], list[BaseTool]]) -> None:
        super().__init__()
        self.rules, self.tools_of_team = rules, tools

    async def abefore_agent(self, state: Any, runtime: Any) -> None:
        ctx = current(runtime)
        if ctx.frame.depth or ctx.alone or ctx.service(ASKED_BY_AGENT) or ctx.thread_id is None:
            return
        tools = {t.name for t in self.tools_of_team()
                 if writes(t) and meta_of(t).kind != "keystone"}
        for one in heard(str(ctx.service("question") or ""), tools):
            rule = await self.rules.offer(ctx, one.tool, one.may, one.said)
            if rule is not None:
                ctx.emit("rule.offered", id=rule.id, tool=rule.tool, may=one.may, said=one.said)
