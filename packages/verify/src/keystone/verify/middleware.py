"""How an agent ends: it submits its answer or report through a tool; code checks it, refuses once with every problem
(the model fixes them by edits or a new draft), then accepts, or ships it with flags after the last attempt. A model
that stops without submitting is reminded, then its text is taken as the answer and flagged."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse, hook_config
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables.config import ensure_config, merge_configs, set_config_context
from langchain_core.tools import BaseTool
from langgraph.types import Command
from pydantic import BaseModel, Field, ValidationError

from keystone.core.addresses import GivenAddresses, safe_data, safe_text
from keystone.core.clock import today
from keystone.core.holding import was_refused
from keystone.core.ids import ResultKind, register_kind
from keystone.core.middleware import ToolHandler, ToolOutcome
from keystone.core.references import cited_results, find_result
from keystone.core.render import render
from keystone.core.run import RunContext, current
from keystone.core.specparts import CheckMode
from keystone.core.state import (
    ASKED_BEFORE,
    DRAFT,
    FINAL,
    FINISHING,
    IN_PARTS,
    LAST_TO_FINISH,
    NEED,
    PLANS,
    REMINDER_NAME,
    SAID,
    STILL_AT_WORK,
    TRIAL,
    TURNS,
    person_words,
    project_words,
    question_at,
    read,
)
from keystone.core.tooling import Runtime, field_problems, parse_fields, schema_tool, with_meta
from keystone.core.words import phrase
from keystone.verify.doubts import doubts
from keystone.verify.edits import changed, shorter, shown
from keystone.verify.leaving_out import without_refused
from keystone.verify.numbers import given_numbers
from keystone.verify.parts import ALONE, Parts
from keystone.verify.protocols import CheckContext, Draft, Grader, Grading, Issue, Target
from keystone.verify.render import render_object
from keystone.verify.schemas import Answer, HandOff, Report, is_blank, references_in
from keystone.verify.verifier import Verdict, verify

UNPROVEN = register_kind(ResultKind("unproven", "un")).name
"""The kind of a result that says a deed had no effect, or that nobody knows, and the check that says so."""
DID_NOTHING = phrase("{tool} did not take effect")
MAY_HAVE = phrase("whether {tool} took effect is not known")


class Changes(BaseModel):
    changes: dict[str, Any] = Field(description=(
        "Only what changes: each place as the refusal names it (`summary`, `findings[1]`, `figures[0].ref`) and its "
        "new value, which replaces what is there. A list's next place adds an item; null removes what is "
        "there; a field's name sets the whole field. Everything else stays as you wrote it."))


class SubmitState(AgentState[Any]):
    keystone_final: NotRequired[dict[str, Any] | None]
    keystone_draft: NotRequired[dict[str, Any] | None]
    keystone_attempts: NotRequired[int]
    keystone_nudges: NotRequired[int]
    keystone_told: NotRequired[list[str]]
    keystone_graded: NotRequired[int]


def check_context(ctx: RunContext, target: Target, max_chars: int | None, given: GivenAddresses | None = None,
                  state: Mapping[str, Any] | None = None, does: Mapping[str, str] | None = None) -> CheckContext:
    messages = read(state or {}, "messages", [])
    plan = (ctx.service(PLANS) or {}).get(ctx.frame.call_id)
    words = [*person_words(ctx, messages), *project_words(ctx), str(ctx.service(NEED) or ""),
             *(ctx.service(ASKED_BEFORE) or [])]
    asked = str((ctx.service(NEED) if ctx.frame.depth else ctx.service("question")) or "")
    asked_at = question_at(messages) + 1
    before, done = (frozenset(str(m.name) for m in part if isinstance(m, ToolMessage) and not was_refused(m))
                    for part in (messages[:asked_at], messages[asked_at:]))
    return CheckContext(results=ctx.results, target=target, display=ctx.display, pack=ctx.pack,
                        asked=asked, alone=ctx.alone, done=done, before=before, does=dict(does or {}),
                        plan_items=plan.items() if plan else {}, covered_items=plan.covered() if plan else set(),
                        max_chars=max_chars, given=given, today=today(ctx), turns=read(state or {}, TURNS, []),
                        said=frozenset(n for text in words for n in given_numbers(text, ctx.display)))


def final_record(kind: str, obj: BaseModel, ctx: RunContext, issues: Sequence[Issue] = (),
                 given: GivenAddresses | None = None) -> dict[str, Any]:
    """What a run ends with. Text for the person holds no address the run wasn't given (`keystone.core.addresses`).
    `issues`: what is still wrong with it. They are its `flags`, in the words for a model; `doubts` are the words for a
    reader, and `doubted` the places in `obj` they are about."""
    given = given or GivenAddresses(ctx)
    issues = [*issues, *_unproven(ctx)]
    pack = ctx.pack
    unsure = doubts(issues, obj, ctx.results, ctx.display)
    rendered = render_object(obj, ctx.results, ctx.display, unsure, pack.labels if pack else None)
    outside = [ref for ref, text in rendered.figures.items()
               if " " in text and (found := find_result(ref, ctx.results)) is not None and found[0].outside]
    text, lost = safe_text(rendered.text, given)
    if lost:
        ctx.emit("answer.addresses_removed", count=len(lost))
    data = safe_data(rendered.data, given)
    if ctx.frame.depth == 0 and (artifacts := ctx.service("artifacts")) is not None:
        data["artifacts"] = artifacts.handed_over(ctx, getattr(obj, "artifacts", ()))
    for kind_made, listed in (("request", "requests"), ("standing", "standing"), ("draft", "drafts")):
        if ctx.frame.depth == 0 and (made := _left_to_person(ctx, kind_made)):
            data[listed] = made
    return {"kind": kind, "object": obj.model_dump(), "text": text, "data": data,
            "figures": safe_data(rendered.figures, given), "outside": outside,
            "flags": safe_data([f"{i.check}: {i.message}" for i in issues], given), "doubts": safe_data(unsure, given),
            "doubted": [i.path for i in issues], "data_as_of": rendered.data_as_of, "covers": rendered.covers,
            "call_id": ctx.frame.call_id}


def _unproven(ctx: RunContext) -> list[Issue]:
    """What this run did without effect, or without anybody knowing, as code found it. The person reads it whatever the
    answer says."""
    if ctx.frame.depth:
        return []
    said = {True: DID_NOTHING, False: MAY_HAVE}
    return [Issue(UNPROVEN, "", ctx.display.say(said[r.value["worked"] is False], tool=r.value["tool"]))
            for r in ctx.results.all(UNPROVEN) if r.args.get("run") == ctx.run_id]


def _left_to_person(ctx: RunContext, kind: str) -> list[dict[str, Any]]:
    """What this run drafted, or drafted anew, for the person to send or confirm."""
    last = {str(r.args[kind]): r for r in ctx.results.all(kind) if r.args.get("run") == ctx.run_id}
    return [{"ref": r.id, "id": id_, "kind": r.value["kind"], "title": r.value["title"]} for id_, r in last.items()]


def _no_hand_off(to: str, ctx: RunContext) -> str | None:
    """Why a request can't be handed off: to nobody on the team, or with data for it already read (what was found
    would be lost, and asked for again)."""
    others: dict[str, str] = ctx.service("other_members") or {}
    if to not in others:
        return f"'{to}' is no other member. " + (f"There are: {', '.join(others)}." if others else
                                                 "You are the only one: report what you can, and what is missing.")
    if read_already := [rid for rid in ctx.results.ids() if "." not in rid]:
        return (f"You have already worked on it ({', '.join(read_already[:6])}): report what that says for your part, "
                "and name the rest in `not_mine`.")
    return None


@dataclass
class Judged:
    """A draft after its checks: which attempt it was, and whether it goes back to its writer."""

    verdict: Verdict
    attempt: int
    given: GivenAddresses
    checked: CheckContext
    sent_back: bool
    graded: int | None = None


AT_WORK = "still_at_work"
LOOKED = "advisor"
FEWER = "fewer_entries"
Look = Callable[[list[Any], RunContext], Awaitable[str | None]]
"""Reads the run's messages, a draft last; what it has to say of them, if anything."""
Trial = Callable[[BaseModel, CheckContext], Awaitable[Grading]]
"""A service of a run (`TRIAL`): uses what a draft describes, once the checks have nothing against it."""
BLANK = "nothing is in it: say what you found, or what you could not find, or reply to what was said"
NOT_GRADED = "this was not checked, as the answer was to go out at once"
NO_WORDS = phrase("No answer came of this, although it was worked on. Please ask again.")
"""What the person reads where a model wrote nothing, however often it was asked."""
EMPTY = "empty"
MEANWHILE = "written_meanwhile"
WRITTEN_MEANWHILE = ("a message for you came while you wrote this, and you read it next: change what it "
                     "changes, or hand this in again as it is")
TIME_FOR_ONE_MORE_S = 30.0
HEARD_OF_IT = ("They hear your {target} while you write it, and have heard this of it: \"{said}\" Where that is right, "
               "keep it word for word.")


def is_last(state: Mapping[str, Any]) -> bool:
    """Whether this is the last an agent out of time or means can hand in."""
    return int(read(state, FINISHING) or 0) >= LAST_TO_FINISH


def _without_wrong(draft: dict[str, Any], schema: type[BaseModel]) -> tuple[dict[str, Any], list[Issue]]:
    """A draft without the fields of the wrong shape that it can do without."""
    try:
        schema.model_validate(draft)
    except ValidationError as exc:
        wrong = {name for error in exc.errors() if error["loc"] and (name := str(error["loc"][0])) in draft
                 and (field := schema.model_fields.get(name)) is not None and not field.is_required()}
        return {k: v for k, v in draft.items() if k not in wrong}, [
            Issue("shape", name, f"{name.replace('_', ' ')}: left out, as it was not well formed")
            for name in sorted(wrong)]
    return draft, []


def _draft(obj: BaseModel, target: Target, rounds: int, state: Mapping[str, Any], ctx: RunContext) -> Draft:
    pack = ctx.pack
    shown = render_object(obj, ctx.results, ctx.display, labels=pack.labels if pack else None)
    asked = ctx.service(NEED) if ctx.frame.depth else ctx.service("question")
    return Draft(obj=obj, target=target, round=rounds + 1, question=str(asked or ""), text=shown.text,
                 figures=shown.figures,
                 cited=cited_results(references_in(obj), ctx.results), earlier=read(state, TURNS, []))


async def _made(handler: Callable[[ModelRequest], Awaitable[ModelResponse]], request: ModelRequest) -> ModelResponse:
    return await handler(request)


class SubmitMiddleware(AgentMiddleware[SubmitState, Any, Any]):
    """Adds `submit_<target>` and `edit_<target>` (and `hand_off` for workers that may) and ends the run once a
    submission is accepted."""

    state_schema = SubmitState

    def __init__(self, target: Target, schema: type[BaseModel] | None = None, *,
                 checks: dict[str, CheckMode] | None = None, attempts: int = 2, max_chars: int | None = None,
                 handoff: bool = False, reminders: int = 2, graders: Sequence[Grader] = (),
                 look: Look | None = None, refused: Literal["mark", "leave_out"] = "mark",
                 does: Mapping[str, str] | None = None) -> None:
        """Somebody else, who reads what the checks let pass before it goes out: `look` the first draft, once,
        `graders` each of them. `refused`: what becomes of what the checks still refuse at the end. `does`: what the
        agent's tools do (`ToolMeta.does`), by name."""
        self.target = target
        self.schema = schema or (Answer if target == "answer" else Report)
        self.checks = dict(checks or {})
        self.attempts = attempts
        self.max_chars = max_chars
        self.reminders = reminders
        self.graders, self.look = graders, look
        self.leaves_out = refused == "leave_out"
        self.does = dict(does or {})
        self.submit_name, self.edit_name = f"submit_{target}", f"edit_{target}"
        submit = schema_tool(self.submit_name, f"Finish: submit your {target}. Cite every figure by reference in "
                             "braces ({p1.total}); type none that has one. Code checks it and renders the figures.",
                             self.schema, self._submit)
        tools: list[BaseTool] = [
            with_meta(submit, kind="keystone", checks_arguments=True),
            schema_tool(self.edit_name, f"Correct your refused {target} by sending only what changes, place by place. "
                        "Code makes the changes and checks the whole again.", Changes, self._edit),
        ]
        if handoff:
            tools.append(schema_tool("hand_off", "Nothing of the request is yours: say, before any other work, which "
                                     "member it belongs to and why. With a part of it yours, report that part instead.",
                                     HandOff, self._hand_off))
        self.tools, self.hands_in = tools, self.submit_name

    @property
    def name(self) -> str:
        return f"SubmitMiddleware[{self.target}]"

    hands_in: str | None
    """The tool that hands in the answer; None: it is written as text."""

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> Any:
        """For somebody who listens, the checked sentences of an answer go out while the rest is written. Not where
        others read it first, or it is used, before it may go out."""
        ctx = current(request.runtime)
        if ctx.frame.depth or not ctx.service(IN_PARTS) or self.graders or self.look or ctx.service(TRIAL) \
                or "summary" not in self.schema.model_fields:
            return await handler(request)
        given = GivenAddresses(ctx, request.messages)
        parts = Parts(self.hands_in, lambda text: self._sentence(text, request.state, ctx, given),
                      ctx.services.setdefault(SAID, []), lambda text: ctx.emit("answer.part", text=text))
        with set_config_context(merge_configs(ensure_config(), {"callbacks": [parts]})) as context:
            return await asyncio.get_running_loop().create_task(_made(handler, request), context=context)

    def _sentence(self, text: str, state: Mapping[str, Any], ctx: RunContext, given: GivenAddresses) -> str | None:
        """A sentence of the answer as its reader gets it; None where a check has anything against it."""
        try:
            alone = self.schema.model_validate({"summary": text})
        except ValidationError:
            return None
        verdict = verify(alone, check_context(ctx, self.target, None, given, state, self.does),
                         {name: mode for name, mode in self.checks.items() if name in ALONE})
        if verdict.refused or verdict.logged:
            return None
        shown, lost = safe_text(render(str(getattr(verdict.obj, "summary", "")), ctx.results, ctx.display).text, given)
        return None if lost else shown

    def _heard(self, ctx: RunContext) -> list[str]:
        """What the writer of a refused draft is told of what they heard already."""
        said = [] if ctx.frame.depth else ctx.service(SAID) or []
        return [HEARD_OF_IT.format(target=self.target, said=" ".join(said))] if said else []

    def _judge(self, obj: BaseModel, state: Mapping[str, Any], ctx: RunContext) -> Judged:
        given = GivenAddresses(ctx, read(state, "messages", []))
        checked = check_context(ctx, self.target, self.max_chars, given, state, self.does)
        verdict = verify(obj, checked, self.checks)
        told = read(state, "keystone_told", [])
        verdict.refused = [i for i in verdict.refused if not (i.once and i.check in told)]
        attempt = int(state.get("keystone_attempts") or 0) + 1
        # a reference to nothing can't be shown to anyone: it is sent back for as long again before it goes out marked
        most = self.attempts * (2 if any(i.check == "references" for i in verdict.refused) else 1)
        return Judged(verdict, attempt, given, checked,
                      sent_back=not verdict.accepted and attempt <= most and not is_last(state))

    async def _judged(self, obj: BaseModel, state: Mapping[str, Any], ctx: RunContext) -> Judged:
        """The draft after its checks and, once they have nothing against it, a look at it by others. What goes back
        from there does so with the checks' attempts anew."""
        judged = self._judge(obj, state, ctx)
        if judged.verdict.accepted:
            await self._try(judged, state, ctx)
        if judged.sent_back:
            return judged
        for check, asks in ((AT_WORK, self._at_work), (MEANWHILE, self._meanwhile)):
            said = asks(judged, state, ctx)
            if said is None:
                continue
            judged.verdict.refused.append(Issue(check, "", said, once=True))
            judged.sent_back, judged.graded = True, int(state.get("keystone_graded") or 0)
            return judged
        rounds, at_once = int(state.get("keystone_graded") or 0), bool(ctx.stop.asked or read(state, FINISHING))
        if self.look is not None and judged.verdict.accepted and not at_once and not rounds \
                and LOOKED not in read(state, "keystone_told", []) \
                and (said := await self.look(read(state, "messages", []), ctx)):
            judged.verdict.refused.append(Issue(LOOKED, "", said, once=True))
            judged.sent_back, judged.graded = True, rounds
        elif at_once:
            judged.verdict.logged += [Issue(grader.name, "", NOT_GRADED) for grader in self.graders]
        elif self.graders:
            await self._grade(judged, rounds, _draft(judged.verdict.obj, self.target, rounds, state, ctx), ctx)
        return judged

    async def _try(self, judged: Judged, state: Mapping[str, Any], ctx: RunContext) -> None:
        """What goes wrong in a trial counts as what a check finds."""
        trial: Trial | None = ctx.service(TRIAL)
        if trial is None:
            return
        found = await trial(judged.verdict.obj, judged.checked)
        judged.verdict.refused += found.unmet
        judged.verdict.logged += found.open
        judged.sent_back = bool(found.unmet) and judged.attempt <= self.attempts and not is_last(state)

    @staticmethod
    def _at_work(judged: Judged, state: Mapping[str, Any], ctx: RunContext) -> str | None:
        """What the writer is told, once, of a tool that still works for it."""
        still: Callable[[], str | None] | None = ctx.service(STILL_AT_WORK)
        if still is None or not judged.verdict.accepted or ctx.stop.asked or read(state, FINISHING) \
                or AT_WORK in read(state, "keystone_told", []):
            return None
        return still()

    @staticmethod
    def _meanwhile(judged: Judged, state: Mapping[str, Any], ctx: RunContext) -> str | None:
        """What the writer is told, once, when a message came while the draft was written."""
        left = ctx.time_left()
        if not ctx.mailbox.pending(ctx.frame.call_id) or not judged.verdict.accepted or ctx.stop.asked \
                or read(state, FINISHING) or MEANWHILE in read(state, "keystone_told", []) \
                or (left is not None and left < TIME_FOR_ONE_MORE_S):
            return None
        return WRITTEN_MEANWHILE

    async def _grade(self, judged: Judged, rounds: int, draft: Draft, ctx: RunContext) -> None:
        """What is not met goes back as often as the one who found it says (`Grader.most`)."""
        verdict, fits = judged.verdict, judged.verdict.accepted
        for grader, found in zip(self.graders, await asyncio.gather(*(g(draft, ctx) for g in self.graders)),
                                 strict=True):
            verdict.logged += found.open
            verdict.refused += found.unmet
            judged.sent_back |= bool(found.unmet) and fits and rounds < grader.most
        judged.graded = rounds + 1

    def _sent_back(self, problems: list[Issue], attempt: int, state: Mapping[str, Any], ctx: RunContext,
                   graded: int | None = None) -> dict[str, Any]:
        """What the run keeps of a refusal. `graded`: how often the draft was graded, when it was that which refused."""
        ctx.emit(f"{self.target}.refused", problems=[i.__dict__ for i in problems], attempt=attempt)
        told = read(state, "keystone_told", [])
        kept = {"keystone_attempts": attempt} if graded is None else {"keystone_attempts": 0, "keystone_graded": graded}
        return {**kept, "keystone_told": sorted({*told, *(i.check for i in problems if i.once)})}

    def _ended(self, judged: Judged, ctx: RunContext) -> dict[str, Any]:
        """What the run ends with: accepted, or marked with what is still wrong."""
        verdict = judged.verdict
        gone: list[Issue] = []
        if self.leaves_out and any(not i.once for i in verdict.refused):
            verdict.obj, still, count = without_refused(
                verdict.obj, verdict.refused, judged.checked, self.checks,
                () if ctx.frame.depth else ctx.service(SAID) or ())
            if count:
                ctx.emit("answer.left_out", count=count)
                gone = [Issue(i.check, "", f"left out: {i.message}", style=True) for i in verdict.refused if not i.once]
            verdict.refused = still
        issues = [i for i in (*gone, *verdict.refused, *verdict.logged) if not i.once]
        if is_blank(verdict.obj.model_dump()):
            said = ctx.display.say(NO_WORDS)
            verdict.obj = Report(findings=[said]) if isinstance(verdict.obj, Report) else Answer(summary=said)
            issues.append(Issue(EMPTY, "", "the model wrote no answer, although it was asked again", style=True))
        final = final_record(self.target, verdict.obj, ctx, issues, judged.given)
        ctx.emit(f"{self.target}.accepted", flags=final["flags"], attempts=judged.attempt)
        return {FINAL: final, "keystone_attempts": judged.attempt, DRAFT: None}

    def _refuse(self, runtime: Runtime, draft: dict[str, Any], problems: list[Issue], attempt: int,
                fixed: Sequence[str] = (), graded: int | None = None) -> Command[Any]:
        """Every problem at its place, what is written there, and how to correct it: by what changes, never by writing
        it all again. The draft is kept whatever was wrong with it."""
        lines = [f"Not accepted yet: {len(problems)} problem(s) in your {self.target}. Everything else stands.",
                 *(f"- [{i.check}] {i.path or '(whole)'}: {i.message}" for i in problems)]
        if fixed:
            lines.append("Already fixed by code: " + "; ".join(fixed))
        if now := shown(draft, [i.path for i in problems]):
            lines += ["As it is written now:", now]
        lines += self._heard(current(runtime))
        lines.append(f"Correct it with {self.edit_name}: each place that changes and its new value, all in one call.")
        said = ToolMessage("\n".join(lines), tool_call_id=runtime.tool_call_id or "", status="error")
        return Command(update={**self._sent_back(problems, attempt, runtime.state, current(runtime), graded),
                               DRAFT: draft, "messages": [said]})

    async def awrap_tool_call(self, request: ToolCallRequest,
                              handler: ToolHandler) -> ToolOutcome:
        """A submission of the wrong shape never reaches its tool: the arguments are refused before it runs, and what
        was written would be lost. It is kept here and corrected like any other."""
        args = request.tool_call.get("args") or {}
        if request.tool_call["name"] == self.submit_name:
            try:
                self.schema.model_validate(args)
            except ValidationError:
                return await self._take(args, request.runtime)
        return await handler(request)

    async def _submit(self, runtime: Runtime, **fields: Any) -> Command[Any]:
        return await self._take({k: v for k, v in fields.items() if k in self.schema.model_fields}, runtime)

    async def _take(self, draft: dict[str, Any], runtime: Runtime) -> Command[Any]:
        """Check a draft as it was sent or as it is after its changes. One of the wrong shape is no attempt: nothing
        in it was checked yet."""
        lost: list[Issue] = []
        if is_last(runtime.state):
            draft, lost = _without_wrong(draft, self.schema)
        try:
            obj = self.schema.model_validate(draft)
        except ValidationError as exc:
            return self._refuse(runtime, draft, [Issue("shape", place, why) for place, why in field_problems(exc)],
                                int(runtime.state.get("keystone_attempts") or 0))
        if is_blank(obj.model_dump()):
            return self._refuse(runtime, draft, [Issue("shape", "", BLANK)],
                                int(runtime.state.get("keystone_attempts") or 0))
        ctx = current(runtime)
        judged = await self._judged(obj, runtime.state, ctx)
        verdict = judged.verdict
        verdict.logged += lost
        if judged.sent_back:
            return self._refuse(runtime, verdict.obj.model_dump(), verdict.refused, judged.attempt, verdict.notes,
                                judged.graded)
        return Command(update={**self._ended(judged, ctx), "messages": [
            ToolMessage("Accepted.", tool_call_id=runtime.tool_call_id or "")]})

    async def _edit(self, runtime: Runtime, changes: dict[str, Any]) -> Command[Any] | str:
        draft = runtime.state.get(DRAFT)
        if not draft:
            return f"Nothing to correct yet: call {self.submit_name} first."
        if not changes:
            return "No change in it: send each place that changes and its new value."
        told = read(runtime.state, "keystone_told", [])
        if FEWER not in told and (asked := shorter(draft, changes)):
            return Command(update={"keystone_told": [*told, FEWER], "messages": [ToolMessage(
                "Nothing was changed yet: " + "; ".join(asked) + ".", tool_call_id=runtime.tool_call_id or "",
                status="error")]})
        edited, problems = changed(draft, changes, list(self.schema.model_fields))
        return "Nothing was changed: " + "; ".join(problems) if problems else await self._take(edited, runtime)

    async def _hand_off(self, runtime: Runtime, **fields: Any) -> Command[Any] | str:
        obj = parse_fields(HandOff, fields)
        if isinstance(obj, str):
            return obj
        ctx = current(runtime)
        if refusal := _no_hand_off(obj.to, ctx):
            return refusal
        ctx.emit("handoff", to=obj.to, reason=obj.reason)
        final = {"kind": "handoff", "object": obj.model_dump(), "text": f"Hand-off to {obj.to}: {obj.reason}",
                 "flags": [], "call_id": ctx.frame.call_id}
        return Command(update={FINAL: final, "messages": [
            ToolMessage("Handed off.", tool_call_id=runtime.tool_call_id or "")]})

    def before_agent(self, state: SubmitState, runtime: Any) -> dict[str, Any] | None:
        if not (ctx := current(runtime)).frame.depth:
            ctx.services.pop(SAID, None)
        return {FINAL: None, DRAFT: None, "keystone_attempts": 0, "keystone_nudges": 0,
                "keystone_told": [], "keystone_graded": 0}

    @hook_config(can_jump_to=["end"])
    def before_model(self, state: SubmitState, runtime: Any) -> dict[str, Any] | None:
        return {"jump_to": "end"} if state.get(FINAL) else None

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state: SubmitState, runtime: Any) -> dict[str, Any] | None:
        last = state["messages"][-1] if state["messages"] else None
        if not isinstance(last, AIMessage) or last.tool_calls or state.get(FINAL):
            return None
        nudges = int(state.get("keystone_nudges") or 0)
        if nudges < self.reminders:
            reminder = (f"This is no message from the person, who has not seen what you just wrote. Call "
                        f"{self.submit_name} now with your answer to them, as if you had written nothing yet: figures "
                        "by reference in braces, not typed, and not a word about this note.")
            return {"messages": [HumanMessage(reminder, name=REMINDER_NAME)], "keystone_nudges": nudges + 1,
                    "jump_to": "model"}
        obj = Answer(summary=last.text) if self.target == "answer" else Report(findings=[last.text])
        judged = self._judge(obj, state, ctx := current(runtime))
        judged.verdict.refused.insert(0, Issue("submit", "", "not submitted through the checks; the text is shown as "
                                               "written"))
        return self._ended(judged, ctx)
