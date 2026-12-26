"""An answer given again by code (`repeat:` on a standing agent). A good answer already is a small program: the calls
that read its figures, and a text that cites them. Code makes the same calls again, puts today's figures into the text
and has every check look at it, with no model.

The words stay as they were, so they must hold whatever the figures say. A comparison ("North leads") does when the
answer states it as a claim, which code tests each time. Whether there are others is read once by a model, when the
answer is kept. If something can't be read again or a claim fails, the agent does the work itself, and its new answer is
the one repeated from then on."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, cast

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage
from pydantic import BaseModel, Field, ValidationError

from keystone.agents.build import Builder
from keystone.agents.unattended import unattended
from keystone.core.check import team
from keystone.core.errors import KeystoneError, described
from keystone.core.references import (
    BRACED,
    Resolved,
    find_all,
    is_whole,
    resolve,
    strings,
    unresolved_reason,
    with_strings,
)
from keystone.core.run import RunContext, current
from keystone.core.specdoc import spec_hash
from keystone.core.specparts import CheckMode
from keystone.core.specs import AgentSpec
from keystone.core.standing import StandingAgent, StandingError
from keystone.core.state import FINAL
from keystone.models import ModelProvider, reply
from keystone.standing.recipes import Step, Tools, Writing, found_at, named_path, run_steps, team_tools, words_of
from keystone.verify import Answer, Report, final_record
from keystone.verify.claims import place_of
from keystone.verify.middleware import check_context
from keystone.verify.protocols import Target
from keystone.verify.schemas import schema_of
from keystone.verify.verifier import verify

if TYPE_CHECKING:
    from keystone.standing.book import Standing

log = logging.getLogger("keystone.standing")

MOST_STEPS = 40
MOST_TOLD = 6
MADE = {"requests": "a request", "drafts": "a mail or an event", "standing": "a standing agent", "artifacts": "a file"}
REPEATED = "repeated"
"""In an answer's record: code gave it."""
TESTED: dict[str, CheckMode] = {"references": "send_back", "figures": "send_back", "claims": "send_back"}
"""The checks of every answer that code gives, whatever its agent has: no model looks at it."""
READING = """An answer was written once and is given again every day, word for word, with new figures: what stands in
[brackets] is filled in anew each time. You find what its words say that could be wrong on another day.

List each statement that new figures could make untrue: a comparison or ranking ("the most", "more than", "only"), a
trend, a judgement ("low", "unusual"), a cause, an advice that follows from the figures, a number that is typed and not
in brackets, names that are typed one by one and read as all there are ("By branch: Harbour [count], Station [count]").
Do not list:
- a statement that only gives what is in brackets, or says what a figure is, where it is from or what it covers;
- one about a row that is picked by its place, such as [branch of number 1 by loans, highest first]: code puts the list
  in that order each time and takes the row that is first then, so "has the most" stays true;
- rows picked by their place that are listed one after the other: code notices when there are more;
- what a table holds and how it is ordered: code makes it again;
- a comparison that is in the list of tested ones, in whatever words: code tests those each time.
Most answers have none: then the list is empty."""


class Reading(BaseModel):
    """What an answer's words say that may not hold on another day."""

    may_be_untrue: list[str] = Field(description="each such statement, in the answer's own words; empty when there are "
                                                 "none")


class Place(BaseModel):
    """Where a figure of the text stands in what is read again."""

    step: str
    path: list[str | int | dict[str, Any]] = Field(default_factory=list)
    what: str


class Listed(Place):
    """A list of which the answer names every row, one by one: with another row it would leave that one out."""

    rows: int


class Script(BaseModel):
    """An answer, and how to give it again."""

    goal: str
    edition: str
    """The team that gave it: an agent that was changed answers itself."""
    kind: str
    answer: dict[str, Any]
    steps: list[Step]
    places: dict[str, Place]
    """By the reference that stands in the answer."""
    listed: list[Listed] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    """The dates that stay as they are."""

    def _shown(self, node: Any) -> Any:
        return with_strings(node, lambda t: BRACED.sub(
            lambda m: f"[{self.places[m.group(1)].what}]" if m.group(1) in self.places else m.group(0), t))

    def words(self) -> list[str]:
        """What it always says, with the name of each figure in its place."""
        return [t for t in strings(self._shown({k: v for k, v in self.answer.items() if k != "claims"})) if t]

    def tested(self) -> list[str]:
        """The comparisons that code tests, with what they are about."""
        return [f"{c['says']} ({c['relation']}: {', '.join(self._shown(c['figures']))})"
                for c in self.answer.get("claims") or []]


def edition_of(builder: Builder, entry: str) -> str:
    made = [spec_hash(s) for s in team(entry, builder.agents)]
    return hashlib.sha256("".join(sorted(made)).encode()).hexdigest()[:16]


def script_of(ctx: RunContext, final: Mapping[str, Any], goal: str, builder: Builder, entry: str) -> Script:
    """How to give this answer again. Raises `StandingError` with the reason when code can't."""
    answer, made = final.get("object") or {}, final.get("data") or {}
    if final.get("kind") not in ("answer", "report"):
        raise StandingError("it was no checked answer")
    if final.get("flags"):
        raise StandingError("it went out with a remark, so its words are not known to hold")
    if left := next((words for key, words in MADE.items() if made.get(key)), None):
        raise StandingError(f"it made {left}, which takes the agent")
    if wrong := _checked(answer, str(final["kind"]), builder.agents[entry], ctx)[2]:
        raise StandingError(f"it would not pass its checks: {wrong}")
    texts = [BRACED.sub(" ", t) for t in strings(answer)]
    work, places = Writing(ctx, team_tools(builder, entry), most=MOST_STEPS), dict[str, Place]()
    for ref in dict.fromkeys(ref for text in strings(answer) for ref in find_all(text)):
        found = resolve(ref, ctx.results)
        if found is None:
            raise StandingError(unresolved_reason(ref, ctx.results))
        step = work.add(found.result)
        path, named = named_path(found, ctx.pack, needed=True, in_order=_by_rank(found, texts, ctx))
        places[ref] = Place(step=step, path=path, what=words_of(found, named))
    if not places:
        raise StandingError("it cites nothing that could be read again")
    listed = []
    for found, rows in _listed_in_full(places, ctx):
        path, named = named_path(found, ctx.pack, needed=True)
        listed.append(Listed(step=work.add(found.result), path=path, what=words_of(found, named), rows=rows))
    return Script(goal=goal, edition=edition_of(builder, entry), kind=str(final["kind"]), answer=dict(answer),
                  steps=work.steps, places=places, listed=listed, dates=sorted(set(work.dates)))


async def may_not_hold(script: Script, models: ModelProvider, model: str | None, *, person: str) -> str | None:
    """Why the answer's words may be untrue with other figures, as a model reads them; None: they hold."""
    said = "The answer:\n" + "\n".join(f"- {w}" for w in script.words())
    said += "\n\nThe tested ones:\n" + ("\n".join(f"- {t}" for t in script.tested()) or "(none)")
    read = await reply(models, model, READING, said, Reading, person=person, effort="low",
                       priority="background")
    return f"new figures could make this untrue: {'; '.join(read.may_be_untrue[:MOST_TOLD])}" if read.may_be_untrue \
        else None


def _by_rank(found: Resolved, texts: list[str], ctx: RunContext) -> bool:
    """Whether a row counts for its place in a ranking ("the most are at [first row]") and not for who it is. It does in
    a list that was put in order, unless the answer types its name."""
    place = place_of(found) if found.result.args.get("order_by") else None
    if place is None:
        return False
    row = resolve(f"{place[0]}[{place[1]}]", ctx.results)
    names = [v for v in strings(row.value) if v] if row else []
    return not any(name in text for name in names for text in texts)


def _listed_in_full(refs: Iterable[str], ctx: RunContext) -> list[tuple[Resolved, int]]:
    """The whole lists of which every row is named, and how many rows they have."""
    named: dict[str, set[int]] = {}
    for ref in refs:
        if (found := resolve(ref, ctx.results)) is not None and (place := place_of(found)) is not None:
            named.setdefault(place[0], set()).add(place[1])
    lists = [(found, rows) for over, rows in named.items() if (found := resolve(over, ctx.results)) is not None]
    return [(found, len(rows)) for found, rows in lists if len(rows) == len(found.value) and is_whole(found)]


async def give_again(script: Script, ctx: RunContext, spec: AgentSpec, tools: Tools) -> dict[str, Any]:
    """The answer with today's figures, as a run ends with it. Raises `StandingError` when it can't be given, or would
    not pass its checks. What it reads is held under a call of its own."""
    number = int(hashlib.sha256(ctx.run_id.encode()).hexdigest()[:8], 16)
    call = f"again{number}"
    reader = ctx.child(spec.name, call, spec.kind)
    names = await run_steps(script.steps, reader, tools)
    refs = {said: f"{call}.{found_at(names[p.step], p.path, p.what, p.step, reader).ref}"
            for said, p in script.places.items()}
    for listed in script.listed:
        now = found_at(names[listed.step], listed.path, listed.what, listed.step, reader)
        if len(now.value) != listed.rows or not is_whole(now):
            raise StandingError(f"it names each of the {listed.rows} {listed.what}, and there are others now")
    said = with_strings(script.answer, lambda t: BRACED.sub(
        lambda m: "{" + refs.get(m.group(1), m.group(1)) + "}", t))
    target, obj, wrong = _checked(said, script.kind, spec, ctx)
    if wrong:
        raise StandingError(f"its words don't hold any more: {wrong}")
    ctx.emit(f"{target}.accepted", flags=[], attempts=0)
    return final_record(target, obj, ctx) | {REPEATED: True}


def _checked(said: dict[str, Any], kind: str, spec: AgentSpec, ctx: RunContext) -> tuple[Target, BaseModel, str]:
    """An answer under the checks of its agent and those that every repeated one must pass; what is wrong with it."""
    ends, target = spec.ending, cast(Target, kind)
    if ends is None:
        raise StandingError(f"'{spec.name}' gives no checked answers any more")
    own = None if spec.ends_in_text else schema_of(ends)
    try:
        obj = (own or (Answer if kind == "answer" else Report)).model_validate(said)
    except ValidationError as exc:
        raise StandingError("its answer has another form now") from exc
    verdict = verify(obj, check_context(ctx, target, getattr(ends, "max_chars", None)), {**ends.checks, **TESTED})
    return target, verdict.obj, "; ".join(i.message for i in [*verdict.refused, *verdict.logged][:MOST_TOLD])


class Repeats(AgentMiddleware):
    """Before an agent begins on a standing agent's goal: whether code can give its answer again."""

    def __init__(self, standing: Standing, spec: AgentSpec) -> None:
        super().__init__()
        self.standing, self.spec = standing, spec

    @hook_config(can_jump_to=["end"])
    async def abefore_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        ctx = current(runtime)
        if ctx.frame.depth or unattended(ctx) is None or ctx.thread_id is None:
            return None
        agent = await self.standing.of_chat(ctx.thread_id)
        if agent is None or not agent.repeat or agent.script is None or agent.entry != self.spec.name:
            return None
        final = await self._given(agent, ctx)
        return None if final is None else {FINAL: final, "messages": [AIMessage(final["text"])], "jump_to": "end"}

    async def _given(self, agent: StandingAgent, ctx: RunContext) -> dict[str, Any] | None:
        builder = self.standing.keystone.builder
        try:
            script = Script.model_validate(agent.script)
            if script.goal != agent.goal or script.edition != edition_of(builder, agent.entry):
                raise StandingError("its goal or its agent was changed")
            final = await give_again(script, ctx, self.spec, team_tools(builder, agent.entry))
        except (KeystoneError, ValidationError) as exc:
            why = exc.message if isinstance(exc, KeystoneError) else described(exc)
            log.info("standing agent %s does its work itself: %s", agent.id, why)
            await self.standing.not_repeated(agent, why)
            return None
        ctx.emit("standing.repeated", standing={"id": agent.id, "name": agent.name, "reads": len(script.steps)})
        return final
