"""Graph-state keys keystone's middleware share. Each middleware declares the keys it uses in its own state schema;
the names live here so areas that don't import each other agree on them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

FINAL: Final = "keystone_final"
"""The accepted answer, report or hand-off of this run: {kind, object, text, data, figures, flags, call_id}."""

DRAFT: Final = "keystone_draft"
"""What was handed in and sent back, to be corrected."""

TURNS: Final = "keystone_turns"
"""Earlier questions of the chat, a record each (`keystone.context.recall.Turn`), written when a question ends."""

CARRIED: Final = "keystone_carried"
"""What the running question carries of the earlier ones, chosen when it arrives: {whole: [numbers], index: text}."""

CLEARINGS: Final = "keystone_clearings"
"""Clearing events of the running question, re-applied identically on every model call."""

AFTER_QUESTION: Final = "keystone_after_question"
"""Text appended after the person's question, computed once per question."""

FINISHING: Final = "keystone_finishing"
"""How many model calls ago an agent out of time or means was told to finish; None: it wasn't."""

SUBMITTING: Final = ("submit_answer", "submit_report")
EDITING: Final = ("edit_answer", "edit_report")
"""The tools an agent hands in with, and those that correct what it handed in (`keystone.verify` makes them)."""

LAST_TO_FINISH: Final = 6
"""How many model calls it may take to finish. What it hands in with the last one goes out, marked with what is wrong
with it: nothing else is left to answer with."""

MOST_STEPS: Final = 9_999
"""How many steps LangGraph lets a run take, as LangChain sets it for its own agents: what ends one is its `limits`."""

RESULTS: Final = "keystone_results"
"""The run's held results, mirrored into state so a checkpointed thread keeps them."""

REMINDER_NAME: Final = "keystone"
"""The `name` on messages keystone adds itself (reminders, steers), so they are not taken for the person's words."""

BY_AGENT: Final = "keystone_agent"
"""The `name` on a question that an agent asked in a thread it opened: it asks, but these are not the person's words."""

ASKED_BY_AGENT: Final = "asked_by_agent"
"""The service that says so of the running question."""

TOLD_BY_AGENT: Final = "told_by_agent"
"""The service that says an agent sent a message into the person's own question."""

SENT: Final = "sent_meanwhile"
"""The service with what the person sent to an agent at work, once it was read."""

SPEAKS_AS: Final = "speaks_as"
"""The service with the name of the one who answers, in a chat where several do."""

GO_AHEAD: Final = "go_ahead"
"""The service with which an app says for one run that a research begins without showing its questions first."""

ENTRY: Final = "entry"
"""The service that names the agent the person asked."""

ASKED_AS: Final = "asked_as"
"""The service that holds what a client calls the running question: the run id it sent."""

TRACE: Final = "trace"
"""The service that says where the run's trace stands: {began, part}. It goes with the run to another server."""

OWN_WORDS: Final = "own_words"
"""The service that holds what counts as the person's own words, said elsewhere (`add_own_words`)."""

INSTRUCTIONS: Final = "instructions"
"""The service that holds what the project wrote in the prompt of the agent at work."""

GOES_ON_ELSEWHERE: Final = "goes_on_elsewhere"
"""The service that says whether another server has the run by now, asked when it is stopped here."""

STILL_OURS: Final = "still_ours"
"""The service that says whether this server still has the run, asked right before something outside is changed."""

STILL_AT_WORK: Final = "still_at_work"
"""The service that says what an agent is told that wants to end while a tool still works for it."""

SPOKEN: Final = "spoken"
"""The service that says that the running question was asked aloud, and what a client says of it in `forwardedProps`."""

IN_PARTS: Final = "in_parts"
"""The service that says that somebody hears the answer: its checked sentences go out while the rest is written."""

SAID: Final = "said_in_parts"
"""The service with the sentences that went out so."""

TRIAL: Final = "trial"
"""The service that uses what a draft describes, once the checks have nothing against it (`keystone.verify`)."""

SPENT_UP: Final = "spent_up"
"""The service that says whether the run has used what it may, for a tool that calls models for long."""

SETTLED: Final = "settled"
"""The service that lists what the person answered while the run worked. It counts as their words."""

QUESTIONS: Final = "questions"
"""The service that lists what members asked the person and wait to be told."""

MEANINGS: Final = "meanings"
"""The service with the terms the person gave a meaning of their own."""

NEED: Final = "need"
ASKED_BEFORE: Final = "asked_before"
"""The services with what a member is asked for, and what the same call of it was asked before."""

PLANS: Final = "plans"
"""The service that holds the run's plans, by the call of the agent that made each."""

PAGES_READ: Final = "pages_read"
SHUT_SITES: Final = "shut_sites"
SKILLS_READ: Final = "skills_read"
"""The services that list what the run has opened, so that its limits hold for the whole team."""

ELSEWHERE: Final = "elsewhere"
"""The service that holds how each call of an agent elsewhere stands, so that a run that goes on asks after it."""


def asks(message: object) -> bool:
    """A message that asks something: the person's, or an agent's in a thread it opened. Not one keystone added, nor one
    a library's middleware did (a summary, a skill)."""
    return (getattr(message, "type", None) == "human" and getattr(message, "name", None) != REMINDER_NAME
            and not (getattr(message, "additional_kwargs", None) or {}).get("lc_source"))


def question_at(messages: Sequence[object]) -> int:
    """Where the running question stands: the last message that asks something. -1: none does."""
    return max((i for i, m in enumerate(messages) if asks(m)), default=-1)


def by_agent(message: object) -> bool:
    return getattr(message, "name", None) == BY_AGENT


def person_words(ctx: Any, messages: Iterable[Any] = ()) -> list[str]:
    """What the person said to this run: the question, their answers to `ask_user`, what they once said their words
    mean, and, for the top agent, their messages. Inside a team the messages are the lead's words, not the person's."""
    asked = "" if ctx.service(ASKED_BY_AGENT) else str(ctx.service("question") or "")
    said = [asked, *map(str, ctx.service(SETTLED) or []),
            *map(str, ctx.service(OWN_WORDS) or [])]
    return said + [m.text for m in messages if asks(m) and not by_agent(m)] if ctx.frame.depth == 0 else said


WITHHELD = "withheld"
"""The service with the tools that the agent a person talks to does without in this chat."""
REMOVED = "removed_agents"
"""The service with the agents of the project that this person does without."""


def add_own_words(ctx: Any, *words: str) -> None:
    """The run may use these as the person's own words: what they wrote elsewhere, and needn't say again."""
    ctx.services[OWN_WORDS] = [*(ctx.service(OWN_WORDS) or []), *words]


def project_words(ctx: Any) -> list[str]:
    """What the project wrote for the agent at work: its prompt and the definitions in it."""
    return list(ctx.service(INSTRUCTIONS) or [])


def read(state: Mapping[str, Any], key: str, default: Any = None) -> Any:
    """A keystone key from graph state seen through a schema that doesn't declare it (`ModelRequest.state`)."""
    value = state.get(key, default)
    return default if value is None else value
