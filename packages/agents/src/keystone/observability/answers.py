"""The answers of a Keystone, kept a while so that somebody can say what they think of them: their person, who runs the
app, or a judge. Kept only with `observability.feedback` or `observability.judges`."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field

from keystone.core.answers import PROBLEM, RATING, AnswerRecord, FeedbackError, Score, answer_id, for_review
from keystone.core.errors import KeystoneError, NotFoundError
from keystone.core.principal import Principal, thread_key
from keystone.core.references import resolve
from keystone.core.results import utcnow
from keystone.core.run import RunContext
from keystone.core.state import AFTER_QUESTION, ASKED_AS, add_own_words, question_at
from keystone.core.strict import Strict
from keystone.core.views import as_evidence
from keystone.observability.work import Watcher, Work, trace_id_of
from keystone.storage import AnswersHere, AnswerStore, LastingAnswers
from keystone.storage.shared import PAGE, Place, StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.agents.asking import Ending

log = logging.getLogger("keystone.observability")
LONGEST_NOTE = 4_000
MOST_STEPS = 200
MOST_EARLIER = 10
NOTED = "noted_wrong"
SAID_WRONG = "The person wrote this against your answer before this one: {}\nMind it from now on."
CUT = "\n[cut here: the agents read more than this]"
STEPS = ("model", "tool", "check", "agent")
Told = Callable[[AnswerRecord, Score], None]


class Feedback(Strict):
    """What a person thinks of an answer."""

    rating: Literal["up", "down"]
    note: str = Field(default="", max_length=LONGEST_NOTE)
    reasons: list[str] = Field(default_factory=list, max_length=10, description=(
        "what was wrong or right, in the words your app offers to choose from"))


class Answers(Watcher):
    """A watcher too: it notes the steps of each run, for who reads later how an answer came about."""

    def __init__(self, keystone: Keystone, *, keep_days: int, evidence_chars: int = 0,
                 store: AnswerStore | None = None) -> None:
        self.keystone = keystone
        self.keep_days = keep_days
        self.evidence_chars = evidence_chars
        self.due: Callable[[AnswerRecord], list[str]] | None = None
        """The rules that are to grade an answer."""
        self.told: Told = lambda *_: None
        """Called with each new score."""
        self.store: StoreInUse[AnswerStore] = StoreInUse(keystone, store, AnswersHere, LastingAnswers)
        self._steps: dict[str, list[dict[str, Any]]] = {}
        self._ended: dict[str, Work] = {}
        keystone.on_forget.append(self._chat_deleted)

    def leave(self) -> None:
        """Keep no more."""
        self.keystone.on_forget.remove(self._chat_deleted)

    # keeping

    def ended(self, work: Work) -> None:
        if work.ctx is None:
            return
        if work.kind == "run":
            self._ended[work.ctx.run_id] = work
        elif work.kind in STEPS:
            steps = self._steps.setdefault(work.ctx.run_id, [])
            if len(steps) < MOST_STEPS:
                steps.append({"kind": work.kind, "name": work.name, "agent": work.agent, "outcome": work.outcome,
                              "ms": round(work.seconds * 1000)}
                             | ({"problems": work.facts["problems"]} if work.facts.get("problems") else {}))

    async def keep(self, ctx: RunContext, ending: Ending) -> None:
        """Called once a run stopped working, after all its watchers were told. Its person never waits on a problem
        here: the answer is not kept, and the log says so."""
        work, steps = self._ended.pop(ctx.run_id, None), self._steps.pop(ctx.run_id, [])
        if work is None or ending.how in ("waiting", "handed_over"):
            return
        try:
            answer = self._record(ctx, work, ending.state, steps)
            if self.due is not None:
                answer = answer.model_copy(update={"due": self.due(answer)})
            if not answer.due:  # what was read is kept for judges, and for as long as one is to come
                answer = answer.model_copy(update={"evidence": ""})
            await (await self.store()).keep(answer)
        except Exception:
            log.exception("an answer could not be kept for feedback")

    def _record(self, ctx: RunContext, work: Work, state: Mapping[str, Any], steps: list[dict[str, Any]]
                ) -> AnswerRecord:
        final, trace_id = work.facts.get("final") or {}, trace_id_of(ctx.run_id)
        messages = state.get("messages") or []
        asked = question_at(messages)
        called = [answer_id(id) for id in (ctx.service(ASKED_AS), messages[asked].id if asked >= 0 else None) if id]
        words = {} if ctx.incognito else {
            "question": str(ctx.service("question") or ""), "text": str(final.get("text") or ""),
            "evidence": evidence_of(ctx, final, state.get(AFTER_QUESTION), self.evidence_chars)}
        return AnswerRecord(
            run_id=ctx.run_id, owner=ctx.principal.hashed_id(), workspace=ctx.principal.workspace,
            thread=ctx.thread_id or ctx.run_id, agent=work.agent, names=called, support=trace_id[:12],
            outcome=work.outcome, error=work.facts.get("code"), flags=list(map(str, final.get("flags") or [])),
            sent_back=sorted({p for s in steps for p in s.get("problems") or []}),
            steps=steps, tokens=work.facts.get("tokens_of_all") or {},
            cost=work.facts.get("cost_of_all"), seconds=round(work.seconds, 3),
            trace_id=trace_id, incognito=ctx.incognito, **words)

    async def _chat_deleted(self, thread: str) -> None:
        await (await self.store()).leave_chat(thread)

    async def tidy(self) -> int:
        """Delete what is older than `keep_days`."""
        return await (await self.store()).tidy(utcnow() - timedelta(days=self.keep_days))

    # what their person says

    async def one(self, person: Principal, thread_id: str, id: str) -> AnswerRecord:
        """The person's own answer: `id` is its run's, or the one its message has in their app."""
        found = await (await self.store()).find(thread_key(person, thread_id), id)
        if found is None:
            raise NotFoundError(f"no answer '{id}' in this chat", fix="answers are kept for a while only")
        return found

    async def rate(self, person: Principal, thread_id: str, id: str, given: Feedback) -> Score:
        """Their thumb, in place of the one they gave before."""
        return await self.score(await self.one(person, thread_id, id), Score(
            run_id="", name=RATING, value=float(given.rating == "up"), good=given.rating == "up",
            comment=given.note.strip(), reasons=given.reasons))

    async def report(self, person: Principal, thread_id: str, id: str, note: str = "") -> str:
        """Something is wrong with it. The code that whoever helps finds it by."""
        answer = await self.one(person, thread_id, id)
        if len(note) > LONGEST_NOTE:
            raise FeedbackError(f"a note may have {LONGEST_NOTE:,} characters")
        await self.score(answer, Score(run_id="", name=PROBLEM, value=1, good=False, comment=note.strip()))
        return answer.support

    async def withdraw(self, person: Principal, thread_id: str, id: str) -> bool:
        """They take back what they said of it, and their words are gone. False when they had said nothing."""
        answer = await self.one(person, thread_id, id)
        said = [s for s in await self.scores([answer]) if s.source == "person"]
        for score in said:
            await self.score(answer, score.model_copy(update={
                "withdrawn": True, "comment": "", "reasons": [], "changed_at": utcnow()}))
        return bool(said)

    async def of_chat(self, person: Principal, thread_id: str) -> list[tuple[AnswerRecord, list[Score]]]:
        """The chat's answers with what their person said of them."""
        return await self._with_scores(await (await self.store()).of_chat(thread_key(person, thread_id)), "person")

    # what is said of them

    async def score(self, answer: AnswerRecord, score: Score) -> Score:
        """Keep a score of this answer and tell who watches."""
        kept = score.model_copy(update={"run_id": answer.run_id})
        await (await self.store()).score(kept)
        self.told(answer, kept)
        return kept

    async def scores(self, answers: Sequence[AnswerRecord]) -> list[Score]:
        return await (await self.store()).scores([a.run_id for a in answers])

    async def bad(self, reader: Principal, *, sent_back: bool = False, limit: int = PAGE, after: Place | None = None
                  ) -> list[AnswerRecord]:
        """Answers of the reader's workspace that somebody or some judge found wrong. Who may read them is for the
        caller to know. `sent_back`: those too of which a check refused a draft."""
        return await (await self.store()).bad(reader.workspace, sent_back=sent_back, limit=limit, after=after)

    async def reviews(self, reader: Principal, most: int, *, sent_back: bool = False) -> list[dict[str, Any]]:
        """All there is on the newest of them."""
        return [await self.review(answer) for answer in await self.bad(reader, sent_back=sent_back, limit=most)]

    async def tell(self, ctx: RunContext) -> None:
        """A run begins: what its person wrote against the answer before it goes along (`feedback.tell_agents`)."""
        if ctx.thread_id is None:
            return
        try:
            chat = await (await self.store()).of_chat(ctx.thread_id)
            noted = [s.comment for s in await self.scores(chat[-1:])
                     if s.source == "person" and not s.good and s.comment]
        except KeystoneError:
            log.warning("what a person noted under an answer could not be read", exc_info=True)
            return
        ctx.services[NOTED] = noted
        add_own_words(ctx, *noted)

    async def by_support(self, reader: Principal, support: str) -> AnswerRecord:
        """The answer of that code, in the reader's workspace."""
        found = await (await self.store()).by_support(support.strip().lower())
        if found is None or found.workspace != reader.workspace:
            raise NotFoundError(f"no answer has the code '{support}'")
        return found

    async def review(self, answer: AnswerRecord) -> dict[str, Any]:
        """All there is on one answer: how it came about, and what was asked before it in its chat, without which "and
        in May?" says nothing."""
        chat = await (await self.store()).of_chat(answer.thread)
        earlier = [a.question for a in chat if a.created_at < answer.created_at and a.question]
        return for_review(answer, await self.scores([answer])) | {
            "steps": answer.steps, "earlier": earlier[-MOST_EARLIER:]}

    async def _with_scores(self, answers: list[AnswerRecord], source: str) -> list[tuple[AnswerRecord, list[Score]]]:
        said = [s for s in await self.scores(answers) if s.source == source]
        return [(a, [s for s in said if s.run_id == a.run_id]) for a in answers]


def noted_wrong(ctx: RunContext, question: str, state: Mapping[str, Any]) -> str | None:
    """What stands after the question (a context provider)."""
    noted = ctx.service(NOTED) if ctx.frame.depth == 0 else None
    return SAID_WRONG.format("; ".join(noted)) if noted else None


def _meaning(ctx: RunContext, ref: str) -> str:
    """What the data dictionary says a cited figure is, so that a judge knows "over 21 days" from a guess."""
    found = resolve(ref, ctx.results)
    field = next((k for k in reversed(found.path) if isinstance(k, str)), None) if found else None
    means = found.result.meanings.get(field) if found and field else None
    return f" ({means})" if means else ""


def evidence_of(ctx: RunContext, final: Mapping[str, Any], told: str | None, most_chars: int) -> str:
    """What the answer rests on: the figures it cites as they read, what the agent was `told` beside the question (the
    day, terms, the questions before), then what the agents held, the newest first."""
    if not most_chars:
        return ""
    parts, room = [], most_chars
    cited = "\n".join(f"{ref} = {reads}{_meaning(ctx, ref)}" for ref, reads in (final.get("figures") or {}).items())
    held = (as_evidence(r) for r in reversed(ctx.results.all()) if r.is_source)
    beside = f"[told with the question]\n{told}" if told else ""
    for part in filter(None, (cited, beside, *held)):
        if len(part) > room:
            parts.append(part[:room] + CUT)
            break
        parts.append(part)
        room -= len(part)
    return "\n\n".join(parts)
