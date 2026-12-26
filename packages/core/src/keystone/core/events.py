"""keystone's own events: what a run does, beside LangGraph's stream. Each is sent on LangGraph's custom stream
(the server turns it into an AG-UI `CUSTOM` event named `keystone.<type>`) and to any subscribed hooks.

The event types and their `data` fields are a stable contract; `EVENT_TYPES` lists them.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from keystone.core.results import utcnow

log = logging.getLogger("keystone.events")

STREAM_KEY = "keystone_event"

EVENT_TYPES: dict[str, str] = {
    "agent.started": "an agent began (agent, kind)",
    "agent.finished": "an agent ended (agent, kind: how, flags)",
    "agent.replaced": "a run goes on with today's versions of agents whose own can't be made again (agents)",
    "delegation.started": "an orchestrator delegated (member, call_id, need)",
    "delegation.finished": "a member reported (member, call_id, status)",
    "model.waited": "a call waited for its turn at the model server (seconds)",
    "tool.failed": "a tool broke; the agent was told (tool, error)",
    "results.held": "a tool's result was held (result_id, kind, source)",
    "task.step_started": "the coding agent runs a step of a data task (step, doing: what it does, in its own words)",
    "task.step": "that step ended (step, ok)",
    "sandbox.moved": "a sandbox failed and the work went on in another (why: stopped, memory, ended or late; repeated: "
                     "steps run again, lost: steps that could not be, changed: names that came out different, seconds)",
    "sandbox.left_out": "a place that fails to start sandboxes is not used for a while (place, why, seconds)",
    "sandbox.taken_back": "sandboxes start at that place again (place)",
    "note.sent": "a member told or asked another something (to: whole call ids, or a member that has not begun; text, "
                 "asks: whether it is a question)",
    "board.changed": "how the pieces of a team's work stand now (pieces: each its id, member, need, status, call, "
                     "waits_for; one a member suggests also by, why)",
    "plan.updated": "the plan was made or changed (version, plan, kept: the steps that stay)",
    "workflow.started": "work in phases began (title, phases: each its id, member, each: the list it goes through)",
    "workflow.phase_started": "a phase began (id, member, pieces: how many)",
    "workflow.phase_ended": "a phase ended (id, result: the list it became, pieces, done, failed, not_run)",
    "workflow.ended": "work in phases ended (title, results: the list each phase became)",
    "research.started": "a research began (title, questions: each its id and what it asks)",
    "research.round_ended": "a round of it ended (round, evidence: findings so far, further: questions asked next, "
                            "states: each question with its state and what is missing)",
    "research.read": "a page was read for it (url, title, result_id)",
    "research.not_read": "a page could not be read (url, title, why, shown: whether the lines of the search count)",
    "research.wants_person": "a page wants a person: they may take the computer, or say no (url, site, wants, seconds)",
    "research.person_over": "what a page wanted of a person is over (site, through: whether they got through)",
    "research.time_up": "its time was up before it was done (title, seconds)",
    "research.not_looked": "what is still open could not be judged (error)",
    "research.ended": "a research ended (title, result: the evidence, evidence: findings, doubted, asked)",
    "route.chosen": "the fast path sent the question straight to one member (member)",
    "remote.status": "an agent elsewhere said how far it is (state, text: its own words)",
    "answer": "the checked answer, from the server (text, flags, data, data_as_of, figures, spent: see run.spent)",
    "answer.refused": "the checks refused a draft (problems, attempt)",
    "answer.left_out": "sentences that were still refused went out of the answer (count)",
    "answer.sent_back": "sent beside a refusal when the agent ends in plain text (target, attempt, problems: how many)",
    "answer.accepted": "the answer passed or shipped with flags (flags, attempts)",
    "answer.addresses_removed": "web addresses nobody gave, or loading markup, were taken out of the text (count)",
    "sources.checked": "what a draft cites from outside was compared with it (target, round, statements, unmet, open)",
    "rubric.graded": "another model graded a draft (target, round, unmet and open: what it said of each)",
    "report.refused": "the checks refused a worker's report (problems, attempt)",
    "report.accepted": "a worker's report passed or went out with flags (flags, attempts)",
    "handoff": "a worker handed the question to another member (to, reason)",
    "question.asked": "the run asks the person (question, options, assumption)",
    "steer.received": "a mid-run message arrived (id, text, target)",
    "steer.delivered": "a running agent read mid-run messages (ids, count)",
    "steer.unread": "the run ended before anyone read a mid-run message (id, text, why)",
    "answer_now.asked": "the person wants the answer now: work stops (none)",
    "advisor.asked": "an agent asked its advisor how to go on (model, about)",
    "spending.limit_reached": "a question, or its person's day, has used what it may (reached: per, what, used, limit)",
    "run.spent": "what the question used, sent as it ends (tokens, read, cached, written, cost, currency, reads: the "
                 "cost in words, models, unpriced, guessed, chat: the same for its whole chat)",
    "artifact.started": "work on an artifact began (kind, title)",
    "artifact.made": "an artifact was made (artifact: its id, kind, title, files, record)",
    "request.drafted": "a request was drafted, or changed, for the person to send (request: its id, kind, title)",
    "draft.made": "a mail or an event was drafted, or changed, for the person to send (draft: id, kind, title, ref)",
    "connection.needed": "a tool wants an account the person has yet to connect, or to connect again (provider, why)",
    "standing.proposed": "a standing agent was proposed for the person to confirm (standing: id, title, kind, runs)",
    "standing.repeated": "code gave a standing agent's last answer again with new figures (standing: id, name, reads)",
    "standing.told": "a standing agent told its person something (its id, kind, name, text, moved, chat)",
    "notice.told": "something happened that nobody watched (its id, kind, what, about, title, text, waits, thread_id)",
    "thread.opened": "an agent began a piece of work in a chat of its own (thread_id, title, channel, "
                     "agent, depth, takes: the seconds such work mostly takes, once known)",
    "work.sent_on": "the assistant's tool call was not run: longer work goes to a chat of its own (tool)",
    "work.handed_on": "another agent answers the question in this chat instead (agent, run_id of its run)",
    "channel.opened": "an agent made a channel for the person (channel: id, name)",
    "chat.titled": "a chat got its name (thread_id, title)",
    "run.carried_on": "another server goes on with the run (run_id)",
    "action.allowed": "an action ran without asking, by the person's standing rule (tool, rule)",
    "rule.offered": "the person said a rule for a tool; it counts in this chat, and is theirs to keep (id, tool, may, "
                    "said)",
    "action.checked": "code read back whether an action worked (tool, id, worked: true, false, or null: not known)",
    "skill.opened": "an agent follows one of the person's skills (id, name)",
    "skill.kept": "a skill an agent wrote down is kept, on the person's yes (id, name)",
    "todo.added": "an agent put an item on the person's to-do list, or suggests one (id, title, state)",
    "todo.changed": "an item changed on the person's yes (id, title, state)",
    "todo.reported": "an agent said how the work on an item went (id, title)",
    "memory.saved": "a line was remembered for the person, changed, or struck out (kind, key, text, before, "
                    "source: agent or person)",
    "tool.left_at_work": "a slow tool goes on while its agent does other work (name, tool)",
    "tool.came_back": "what a slow tool brought is there for its agent (name, tool, seconds)",
    "folder.saved": "a file was written into the person's folder (path, by: the agent, how: data, text or program)",
    "computer.not_opened": "an address was refused or did not open (site, why)",
    "computer.used": "an agent used its computer (part: browser, terminal or screen, did)",
    "context.cleared": "old results were cleared or set aside (count, tokens_before, tokens_after)",
}


class Event(BaseModel):
    type: str
    data: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None
    agent: str | None = None
    call_id: str | None = None
    at: datetime = Field(default_factory=utcnow)

    @property
    def name(self) -> str:
        return f"keystone.{self.type}"


Hook = Callable[[Event], Awaitable[None] | None]
_HOOKS: list[Hook] = []


def subscribe(hook: Hook) -> Callable[[], None]:
    """Call `hook` with every event; returns a function that unsubscribes it."""
    _HOOKS.append(hook)
    return lambda: _HOOKS.remove(hook) if hook in _HOOKS else None


def _stream_writer() -> Callable[[Any], None] | None:
    try:
        from langgraph.config import get_stream_writer

        return get_stream_writer()
    except (RuntimeError, ImportError, KeyError):
        return None


def send(event: Event) -> None:
    """Send `event` on the run's stream (when inside one) and to synchronous hooks."""
    if (writer := _stream_writer()) is not None:
        try:
            writer({STREAM_KEY: event.model_dump(mode="json")})
        except Exception:
            log.debug("no stream to write %s to", event.type)
    for hook in list(_HOOKS):
        if inspect.iscoroutinefunction(hook):
            continue
        try:
            hook(event)
        except Exception:
            log.exception("event hook failed for %s", event.type)
