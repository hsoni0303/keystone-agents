"""What a chat's next question carries of its earlier ones, chosen once when the question arrives and the same for
every model call of it. Each finished question leaves one record (its words, what was settled, the accepted answer by
reference, what that rests on); the messages it was worked out in are not sent again.

Records are carried whole (the question and its answer as messages), shortly (a few lines in the index) or by the
question's words, within one share of the model's window: the latest first, then those nearest to the new question.
So a long chat costs what a short one does, and nothing is summarised by a model."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, NotRequired

from langchain.agents.middleware import AgentState, ModelRequest
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage

from keystone.context.config import EarlierSettings, RecallSettings
from keystone.context.ranking import BM25, fuse, ranked, words
from keystone.context.recall import Turn, entry, newest_reads, recall_index, summary_of
from keystone.core.middleware import RequestMiddleware
from keystone.core.references import find_all, held_for
from keystone.core.results import Results
from keystone.core.run import RunContext, current
from keystone.core.sources import named_sources
from keystone.core.state import CARRIED, FINAL, SENT, SPEAKS_AS, TURNS, asks, by_agent, question_at, read
from keystone.core.tokens import CHARS_PER_TOKEN, DEFAULT_CONTEXT_TOKENS, estimate, has_reasoning, without_reasoning


class EarlierState(AgentState[Any]):
    keystone_turns: NotRequired[list[Turn]]
    keystone_final: NotRequired[dict[str, Any] | None]
    keystone_carried: NotRequired[dict[str, Any] | None]


def answer_of(turn: Turn) -> dict[str, Any]:
    """The accepted answer as it was submitted, without its empty fields."""
    answer = turn.get("answer")
    return {k: v for k, v in answer.items() if v not in (None, [], {}, "")} if isinstance(answer, dict) else \
        {"summary": str(answer or "")}


def said_of(turn: Turn) -> str:
    """The accepted answer as text, for an agent that writes its answers: its references where it is text alone."""
    answer = answer_of(turn)
    return str(answer["summary"]) if set(answer) == {"summary"} else str(turn.get("text") or "")


def as_messages(turn: Turn, *, in_text: bool = False) -> list[AnyMessage]:
    """A question carried whole: the person's words, what they settled, and the answer as the call that gave it, or
    `in_text`: an agent that has no such tool would imitate the call."""
    n = turn["n"]
    out: list[AnyMessage] = [HumanMessage(str(turn["question"]), id=turn.get("id") or f"earlier-{n}")]
    for i, asked in enumerate(turn.get("asked") or []):
        call = f"asked-{n}-{i}"
        out += [AIMessage("", id=call, tool_calls=[{"name": asked["tool"], "args": asked["args"], "id": call}]),
                ToolMessage(asked["reply"], id=f"{call}-reply", tool_call_id=call, name=asked["tool"])]
    if in_text:
        return [*out, AIMessage(said_of(turn), id=f"answered-{n}")]
    call, name = f"answered-{n}", f"submit_{turn['kind']}"
    return [*out, AIMessage("", id=call, tool_calls=[{"name": name, "args": answer_of(turn), "id": call}]),
            ToolMessage("Accepted.", id=f"{call}-reply", tool_call_id=call, name=name)]


def settled(messages: Sequence[AnyMessage], tools: Sequence[str]) -> list[dict[str, Any]]:
    """What the person was asked while a question ran, with their replies."""
    calls = {c.get("id"): c for m in messages if isinstance(m, AIMessage) for c in m.tool_calls if c["name"] in tools}
    return [{"tool": calls[m.tool_call_id]["name"], "args": calls[m.tool_call_id]["args"], "reply": str(m.text)}
            for m in messages if isinstance(m, ToolMessage) and m.tool_call_id in calls and m.status != "error"]


def choose(turns: Sequence[Turn], question: str, budget: int, cost: Callable[[Turn, str], int]) -> dict[int, str]:
    """Each question's level, all of them within `budget` tokens. The latest comes first, as fully as it fits (a
    follow-up reads against it); then every one is at least named while the names fit; then each, best first, gets the
    fullest level that still does."""
    if not turns:
        return {}
    near = BM25([words(f"{t['question']} {summary_of(t)}") for t in turns]).scores(words(question))
    latest = len(turns) - 1
    order = [turns[i] for i in [latest, *(i for i in fuse([range(latest, -1, -1), ranked(near)]) if i != latest)]]
    levels: dict[int, str] = {}
    held: dict[int, int] = {}
    left = budget

    def give(turn: Turn, *wanted: str) -> None:
        nonlocal left
        n = turn["n"]
        for level in wanted if turn.get("kind") else ("named",):
            if (more := (size := cost(turn, level)) - held.get(n, 0)) <= left:
                levels[n], held[n] = level, size
                left -= more
                return

    give(order[0], "full", "short", "named")
    for turn in order[1:]:
        give(turn, "named")
    for turn in order[1:]:
        if turn["n"] in levels:
            give(turn, "full", "short")
    return levels


def carry(turns: Sequence[Turn], question: str, results: Results, budget: int, recall: RecallSettings,
          chars_per_token: float = CHARS_PER_TOKEN) -> dict[str, Any]:
    """What the running question carries: the questions sent whole, and the index of all that are carried."""

    newest = newest_reads(results)

    def cost(turn: Turn, level: str) -> int:
        text = "\n".join(entry(turn, level, results, recall, set(), newest))
        if level == "full":
            text += str(turn["question"]) + json.dumps([answer_of(turn), turn.get("asked")], default=str)
        return estimate(text, chars_per_token)

    levels = choose(turns, question, budget, cost)
    return {"whole": [n for n, level in levels.items() if level == "full"],
            "index": recall_index(turns, levels, results, recall)}


def with_earlier(messages: Sequence[AnyMessage], turns: Sequence[Turn], whole: Sequence[int], *,
                 in_text: bool = False) -> list[AnyMessage]:
    """The questions carried whole in place of every earlier message, then the running question's own messages."""
    start = max(0, question_at(messages))
    return [*(m for t in turns if t["n"] in whole for m in as_messages(t, in_text=in_text)), *messages[start:]]


class EarlierTurns(RequestMiddleware[EarlierState]):
    """Puts the chat's earlier questions into each request as `carry` chose them, and records each question when it
    ends."""

    state_schema = EarlierState

    def __init__(self, settings: EarlierSettings | None = None, recall: RecallSettings | None = None, *,
                 window: int | Callable[[], int] = DEFAULT_CONTEXT_TOKENS,
                 chars_per_token: float = CHARS_PER_TOKEN, in_text: bool = False) -> None:
        super().__init__()
        self.settings = settings or EarlierSettings()
        self.recall = recall or RecallSettings()
        self.window = window
        self.ratio = chars_per_token
        self.in_text = in_text

    def before_agent(self, state: EarlierState, runtime: Any) -> dict[str, Any] | None:
        turns = self._with_stopped(state)
        if not turns:
            return {CARRIED: None}
        asked = question_at(state["messages"])
        question = str(state["messages"][asked].text) if asked >= 0 else ""
        window = self.window() if callable(self.window) else self.window
        return {TURNS: turns, CARRIED: carry(turns, question, current(runtime).results,
                                             int(window * self.settings.share), self.recall, self.ratio)}

    @staticmethod
    def _with_stopped(state: EarlierState) -> list[Turn]:
        """The chat's records, with the questions that never got an answer (stopped, failed) in their place."""
        known: dict[str, Turn] = {str(t.get("id")): t for t in state.get(TURNS) or []}
        asked = [m for m in state["messages"] if asks(m)][:-1]
        found = [known.pop(str(m.id), {"id": m.id, "question": str(m.text), "kind": None}) for m in asked]
        return [{**t, "n": n} for n, t in enumerate([*known.values(), *found], 1)]

    def prepared(self, request: ModelRequest) -> ModelRequest:
        carried = read(request.state, CARRIED)
        if not self.settings.enabled or not carried:
            return request
        return request.override(messages=with_earlier(request.messages, read(request.state, TURNS, []),
                                                      carried["whole"], in_text=self.in_text))

    def after_agent(self, state: EarlierState, runtime: Any) -> dict[str, Any] | None:
        messages = state["messages"]
        start = question_at(messages)
        if start < 0:
            return None
        turns = state.get(TURNS) or []
        record = self._record(messages[start:], state.get(FINAL) or {}, current(runtime))
        update: dict[str, Any] = {TURNS: [*turns, {**record, "n": len(turns) + 1}]}
        if self.settings.strip_reasoning:
            # never sent again, and the chat is loaded at every step of every later question
            update["messages"] = [without_reasoning(m) for m in messages[start:]
                                  if isinstance(m, AIMessage) and m.id and has_reasoning(m)]
        return update

    def _record(self, messages: Sequence[AnyMessage], final: dict[str, Any], ctx: RunContext) -> Turn:
        answer = final.get("object") or final.get("text")
        cited = find_all(json.dumps(answer, ensure_ascii=False, default=str))
        rests = [r.id for ref in cited if (r := held_for(ref, ctx.results)) is not None]
        outside = final.get("outside") or []
        figures = [(ref, reads) for ref, reads in (final.get("figures") or {}).items() if ref not in outside]
        return {"id": messages[0].id, "question": str(messages[0].text),
                "asked": settled(messages, self.settings.keep_tools), "kind": final.get("kind"), "answer": answer,
                "text": final.get("text"), "results": list(dict.fromkeys(rests)),
                "sources": [s.model_dump(mode="json") for s in named_sources(cited, ctx.results, ctx.display)],
                "figures": dict(figures[:self.settings.figures]), "outside": bool(outside), "alone": ctx.alone,
                "by_agent": by_agent(messages[0]), "by": ctx.service(SPEAKS_AS), "sent": list(ctx.service(SENT) or []),
                "at": datetime.now(UTC).isoformat()}
