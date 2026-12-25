"""What a follow-up can bring back of a chat's earlier questions: the index the agent reads after the question, and the
`recall` tool. An earlier result is used again only while it still holds (`why_not`)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from operator import itemgetter
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from keystone.context.config import RecallSettings
from keystone.core.display import DEFAULT_DISPLAY, figure
from keystone.core.ids import kind as result_kind
from keystone.core.references import bare, braced, held_for, rests_on
from keystone.core.results import Result, Results
from keystone.core.run import RunContext, current
from keystone.core.state import TURNS
from keystone.core.tooling import Runtime
from keystone.core.views import shortened

Turn = dict[str, Any]
"""One finished question of the chat: {n, id, question, asked, kind, answer, text, results, figures,
outside, alone, by_agent, at}."""
Newest = Mapping[tuple[str, str], Result]
NUMBER = re.compile(r"(?:question\s*|q)(\d+)", re.IGNORECASE)
SHORT_CHARS = 400
"""Of an answer, in the index of earlier questions."""
QUESTION_CHARS, ARGUMENT_CHARS = 200, 80
"""Of a question, and of one argument of a read, there."""


def _asked(result: Result) -> tuple[str, str]:
    return str(result.source), json.dumps(result.args, sort_keys=True, default=str)


def newest_reads(results: Results) -> Newest:
    """The latest result of each read, by what was asked of which source."""
    dated = [(r.fresh_at, r) for r in results.all() if r.fresh_at]
    return {_asked(r): r for _, r in sorted(dated, key=itemgetter(0))}


def why_not(result: Result, results: Results, settings: RecallSettings, now: datetime | None = None, *,
            newest: Newest | None = None) -> str | None:
    """Why an earlier result can't be used now, or None when it can: something it rests on was read again since, or
    was read too long ago. `newest`: the `newest_reads`, for who asks about many."""
    newest = newest_reads(results) if newest is None else newest
    for used in rests_on(result, results):
        if used.fresh_at is None or result_kind(used.kind).action:
            continue
        newer = newest.get(_asked(used))
        if newer is not None and newer.fresh_at is not None and newer.fresh_at > used.fresh_at:
            return f"{used.source} was read again since: use {newer.id}"
        if settings.fresh_hours is not None:
            age = (now or datetime.now(UTC)) - used.fresh_at
            if age > timedelta(hours=settings.fresh_hours):
                return f"it was read on {figure(used.fresh_at.isoformat(), 'datetime', DEFAULT_DISPLAY)}: read it again"
    return None


def _short_args(value: Any, most: int) -> Any:
    if isinstance(value, dict):
        return {k: _short_args(v, most) for k, v in value.items() if v not in (None, "", [], {})}
    if isinstance(value, list) and len(value) > most:
        return [*(_short_args(v, most) for v in value[:most]), f"… {len(value) - most} more"]
    return shortened(value, ARGUMENT_CHARS) if isinstance(value, str) else value


def what(result: Result, settings: RecallSettings) -> str:
    """What a result is, in a line: where it came from and what it was asked for."""
    args = _short_args(result.args, settings.args_shown)
    return f"{result.source or result.kind}{' ' + json.dumps(args, ensure_ascii=False, default=str) if args else ''}"


def said_in(turn: Turn) -> str:
    """The answer as the person read it; one that shows outside text by reference, so no page's words come back into a
    prompt unfenced."""
    if turn.get("outside"):
        return json.dumps(turn.get("answer"), ensure_ascii=False, default=str)
    return str(turn.get("text") or "").strip()


def summary_of(turn: Turn) -> str:
    """An answer's first words as the person read them, whole sentences where they fit."""
    text = said_in(turn).split("\n\n")[0]
    if len(text) <= SHORT_CHARS:
        return text
    cut = text[:SHORT_CHARS]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > 0 else cut + " …"


def entry(turn: Turn, level: str, results: Results, settings: RecallSettings, described: set[str],
          newest: Newest) -> list[str]:
    """One earlier question's lines at a level: `named` its words, `short` its summary and results, `full` (its answer
    stands in the messages) its results and the figures it gave. `described`: results a later question's lines say."""
    question = " ".join(str(turn.get("question") or "").split())
    head = f"- Q{turn['n']}: {question[:QUESTION_CHARS]}"
    if not turn.get("kind"):
        return [f"{head} (stopped before an answer)"]
    if level == "named":
        return [head]
    lines = [head]
    if level == "short" and (summary := summary_of(turn)):
        lines.append(f"  answered: {summary}")
    for rid in turn.get("results") or []:
        result = results.get(rid)
        if result is None:
            lines.append(f"  {rid}: no longer held, read it again")
        elif rid in described:
            lines.append(f"  {rid}: see below")
        else:
            described.add(rid)
            reason = why_not(result, results, settings, newest=newest)
            lines.append(f"  {rid}: {what(result, settings)}" + (f" (can't be used: {reason})" if reason else ""))
    if level == "full" and (figures := turn.get("figures")):
        lines.append("  gave: " + "; ".join(f"{braced(ref)} = {reads}" for ref, reads in figures.items()))
    return lines


def recall_index(turns: Sequence[Turn], levels: dict[int, str], results: Results, settings: RecallSettings
                 ) -> str | None:
    """The earlier questions as the agent reads them after the new one, in the chat's order. Each result is described
    once, at the latest question that rests on it."""
    shown = [t for t in turns if levels.get(t["n"])]
    if not settings.enabled or not shown:
        return None
    described: set[str] = set()
    newest = newest_reads(results)
    blocks = [entry(t, levels[t["n"]], results, settings, described, newest) for t in reversed(shown)]
    lines = ["Earlier in this chat:", *(line for block in reversed(blocks) for line in block)]
    if len(shown) < len(turns):
        lines.append(f"- {len(turns) - len(shown)} older questions are not listed.")
    lines.append("recall('Q<number>') brings a question's answer back. An earlier result can be cited again once "
                 "recall('<its id>') says it still holds.")
    return "\n".join(lines)


def _recalled_question(turns: Sequence[Turn], n: int, ctx: RunContext, settings: RecallSettings) -> str:
    turn = next((t for t in turns if t["n"] == n), None)
    if turn is None:
        return f"This chat has no finished question {n}: it has {', '.join(f'Q{t['n']}' for t in turns) or 'none'}."
    lines = entry(turn, "full", ctx.results, settings, set(), newest_reads(ctx.results))
    return "\n".join([*lines, "  its answer:", said_in(turn)])


def recall_tool(settings: RecallSettings | None = None) -> BaseTool:
    chosen = settings or RecallSettings()

    async def recall(id: str, runtime: Runtime) -> str:
        """Bring back something from an earlier question of this chat: a question by its number ('Q3') with its whole
        answer, or a result by its id, after checking it still holds (nothing it rests on was read again since)."""
        ctx = current(runtime)
        turns = runtime.state.get(TURNS) or [] if isinstance(runtime.state, dict) else []
        if number := NUMBER.fullmatch(id.strip().strip("{}\"'")):
            return _recalled_question(turns, int(number.group(1)), ctx, chosen)
        result = held_for(bare(id), ctx.results)
        if result is None:
            named = list(dict.fromkeys(rid for t in turns for rid in t.get("results") or []))
            return f"No earlier result '{id}'. The answers of this chat rest on: {', '.join(named) or 'none'}."
        if reason := why_not(result, ctx.results, chosen):
            return f"{result.id} can't be used: {reason}."
        return json.dumps({"recalled": result.id, "what": what(result, chosen),
                           "note": "it still holds: cite it by reference as usual; read_back shows it"},
                          ensure_ascii=False)

    return StructuredTool.from_function(coroutine=recall, name="recall")
