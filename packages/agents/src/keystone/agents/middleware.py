"""The middleware an agent has, in its fixed order: what bounds and steers a run, what each prompt carries, what checks
the results and the answer, what the project adds, and last of all the model call itself."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from langchain_core.tools import BaseTool

from keystone.agents.advisor import advisor_of
from keystone.agents.again import KeepsCalls, calls_to_go_on_with
from keystone.agents.answer_now import AnswerNow
from keystone.agents.approvals import approval_middleware
from keystone.agents.bounds import Bounds
from keystone.agents.frame import RunFrame
from keystone.agents.grading import graders_of
from keystone.agents.ledger import plan_reminder
from keystone.agents.library import LibraryParts
from keystone.agents.machines import parts_of
from keystone.agents.members import members_of
from keystone.agents.notes import ReadsNotes
from keystone.agents.plans import PlanEnd
from keystone.agents.proving import Proves
from keystone.agents.router import Router
from keystone.agents.same_again import SameAgain
from keystone.agents.slow import SlowTools, slow_among
from keystone.agents.steering import Steering
from keystone.agents.toolset import lent, named
from keystone.agents.unattended import HeldBack, nobody_there
from keystone.artifacts import made_files
from keystone.computer.seeing import SeeScreen
from keystone.context import (
    AfterQuestion,
    ApproxCounter,
    ContextBudget,
    ContextConfig,
    EarlierTurns,
    GlossaryIndex,
    Offload,
    PromptCounter,
    ServerCounter,
    earlier_questions,
    glossary_provider,
    marks,
    the_day,
)
from keystone.context.after_question import Provider
from keystone.context.config import TERMS_TOLD
from keystone.core.depth import depth_words
from keystone.core.features import Features
from keystone.core.run import RunContext
from keystone.core.specparts import SlowSettings
from keystone.core.specs import AgentSpec, OrchestratorSpec, WorkerSpec
from keystone.core.state import ASKED_BY_AGENT
from keystone.core.tooling import meta_of
from keystone.models import (
    ConfiguredModels,
    FitRequest,
    LocalModelMiddleware,
    ModelCallMiddleware,
    ModelCalls,
    ModelConfig,
    PromptCaching,
    calls_for,
)
from keystone.tools import (
    ResultCapture,
    ToolGuard,
    attached_files,
    drafted_requests,
)
from keystone.tools.screen import on_screen
from keystone.verify import PlainText, SubmitMiddleware
from keystone.verify.protocols import Target
from keystone.verify.schemas import schema_of

if TYPE_CHECKING:
    from keystone.agents.build import Builder


def middleware_of(team: Builder, spec: AgentSpec, tools: list[BaseTool]) -> list[Any]:
    library = team.library(spec)
    config = team.config_for(spec)
    on = team.features_for(spec)
    held_back = HeldBack([*spec.approval, *library.waits()], library.outside_files())
    frame = RunFrame(spec, team.authored(spec), small_list_rows=config.small_list_rows)
    stack: list[Any] = [frame, Bounds(spec, team.spending), held_back,
                        *_slow(spec, on, tools), SameAgain(tools), ToolGuard(), *_proves(tools)]
    if on.steering:
        stack += [Steering(), AnswerNow(lambda: team.models.get(spec.model, "low"))]
    if any(together.notes for together in team.works_beside(spec.name)):
        stack.append(ReadsNotes())
    if isinstance(spec, OrchestratorSpec):
        stack.append(PlanEnd())
        stack += _kept_calls(team, spec.name)
    if on.router and isinstance(spec, OrchestratorSpec) and spec.router is not None and spec.member_refs():
        name = spec.router.model or spec.model
        stack.append(Router(spec, team.models.get(name, "low"), members_of(spec, team), _calls(team, name, on)))
    stack += _prompt_middleware(team, spec, config, library, clear=on.clear_old_results)
    stack += _model_repair(team, spec, on)
    stack += _result_middleware(config, on)
    stack.append(_submit(team, spec, on, tools))
    stack += approval_middleware(spec, tools, library.waits(), rules=team.rules and on.approvals)
    for extra in team.extra_middleware:
        stack += list(extra(spec, team))

    def inside(own: list[BaseTool]) -> list[Any]:
        """What a sub-agent with these tools has of it. What waits for the person's word waits there too."""
        return [Bounds(spec, team.spending, helper=True), held_back, SameAgain(own), ToolGuard(), *_proves(own),
                *_model_repair(team, spec, on), *_result_middleware(config, on),
                *approval_middleware(spec, own, library.waits(), rules=team.rules and on.approvals),
                *_model_call(team, spec, on)]

    stack += [*library.files(), *library.skilled(), *library.subagents(lent(tools), inside)]
    stack += [library.middleware(m) for m in (*team.middleware, *spec.middleware)]
    stack += [SeeScreen()] if "screen" in parts_of(spec, on) else []
    return [*stack, *_model_call(team, spec, on)]


def _proves(tools: list[BaseTool]) -> list[Any]:
    return [Proves()] if any(meta_of(t).check for t in tools) else []


def _providers(team: Builder, spec: AgentSpec, config: ContextConfig) -> list[Provider]:
    providers: list[Provider] = [the_day, on_screen, _who_reads(spec), nobody_there, earlier_questions,
                                 calls_to_go_on_with]
    providers += [lambda ctx, question, state: depth_words(team.depths, ctx)] if team.depths else []
    if team.pack is not None and team.pack.glossary.terms:
        providers.append(glossary_provider(GlossaryIndex(list(team.pack.glossary.terms)), config.glossary.top_k
                                           or TERMS_TOLD["worker"]))
    if team.memory and (kinds := team.remembers(spec.name)):
        providers.append(team.memory.provider(kinds))
    providers += [attached_files] if team.reads_files(spec.name) else []
    providers += [made_files] if team.makes_files(spec.name) else []
    providers += [drafted_requests] if team.drafts_requests(spec.name) else []
    providers += [note for tool, note in team.notes_of_tools.items() if tool in named(spec)]
    return providers + team.notes


def _who_reads(spec: AgentSpec) -> Provider:
    """How the agent speaks to who asked it: a person that reads the answer, or another agent."""
    def words(ctx: RunContext, question: str, state: dict[str, Any]) -> str | None:
        if ctx.frame.depth or ctx.service(ASKED_BY_AGENT):
            return spec.for_lead
        return None if ctx.alone else spec.for_person

    return words


def _counter(config: ContextConfig, model: ModelConfig | None) -> PromptCounter | None:
    """The model server's own tokenizer where it has one; None: characters."""
    if not config.count_with_server or model is None or not model.is_local or not model.base_url:
        return None
    return ServerCounter(model.base_url, model.model, fallback=ApproxCounter(config.approx_chars_per_token),
                         api_key=model.api_key.get_secret_value() if model.api_key else None)


def _kept_calls(team: Builder, name: str) -> list[Any]:
    """Where a lead of the agent's team may ask members again, what keeps the calls they go on with."""
    rules = [together.ask_again for together in team.works_together(name) if together.ask_again]
    return [KeepsCalls(max((r.keep for r in rules if r.within == "chat"), default=0))] if rules else []


def _prompt_middleware(team: Builder, spec: AgentSpec, config: ContextConfig,
                       library: LibraryParts, *, clear: bool) -> list[Any]:
    """What decides how much of the chat and of the run each prompt carries, in the model's own window."""
    ratio = config.approx_chars_per_token

    def window() -> int:
        return team.models.context_tokens(spec.model)

    stack: list[Any] = []
    if config.earlier.enabled or team.remembers(spec.name):
        whole = config.summary.enabled and config.summary.of == "chat"
        earlier = config.earlier.model_copy(update={"enabled": False}) if whole else config.earlier
        stack.append(EarlierTurns(earlier, config.recall, window=window, chars_per_token=ratio,
                                  in_text=spec.ends_in_text))
    if config.summary.enabled:
        stack += library.summary(marks(window(), config.budget)[0])
    stack.append(AfterQuestion(_providers(team, spec, config)))
    if config.budget.enabled and clear:
        stack.append(ContextBudget(config.budget, window=window, counter=_counter(config, _configured(team, spec)),
                                   chars_per_token=ratio, reminder=plan_reminder))
    return stack


def _slow(spec: AgentSpec, on: Features, tools: list[BaseTool]) -> list[Any]:
    slow = slow_among(spec, tools) if on.slow_tools else {}
    return [SlowTools(slow, (spec.slow or SlowSettings(tools=list(slow))).after_seconds)] if slow else []


def _configured(team: Builder, spec: AgentSpec) -> ModelConfig | None:
    return team.models.config(spec.model) if isinstance(team.models, ConfiguredModels) else None


def _model_repair(team: Builder, spec: AgentSpec, on: Features) -> list[Any]:
    model = _configured(team, spec)
    return [LocalModelMiddleware(repair=on.tool_arg_repair, keep_reasoning=model.reasoning == "keep")] \
        if model is not None and model.is_local else []


def _model_call(team: Builder, spec: AgentSpec, on: Features) -> list[Any]:
    """What comes last: the call as it is sent, once more where the model refused a part of it, and the sending."""
    model = _configured(team, spec)
    return [FitRequest(), PromptCaching(model.cache if model is not None else "5m"),
            ModelCallMiddleware(_calls(team, spec.model, on))]


def _result_middleware(config: ContextConfig, on: Features) -> list[Any]:
    aside = [Offload(config.offload, chars_per_token=config.approx_chars_per_token)] \
        if config.offload.enabled and on.offload else []
    return [*aside, ResultCapture()]


def _calls(team: Builder, model: str | None, on: Features) -> ModelCalls:
    return calls_for(team.models, model, team.queue, queued=on.model_queue)


def _submit(team: Builder, spec: AgentSpec, on: Features, tools: Sequence[BaseTool]) -> SubmitMiddleware:
    target: Target = "answer" if isinstance(spec, OrchestratorSpec) else "report"
    ends = spec.ending
    if ends is None:
        return SubmitMiddleware(target)
    advisor = advisor_of(team, spec, tools) if spec.advisor is not None and spec.advisor.before_answer else None
    how: dict[str, Any] = {"checks": ends.checks, "attempts": ends.attempts,
                           "max_chars": getattr(ends, "max_chars", None), "refused": ends.refused,
                           "graders": graders_of(spec, on, team.models, team.root),
                           "look": advisor.look if advisor is not None else None,
                           "does": {t.name: does for t in tools if (does := meta_of(t).does)}}
    if spec.ends_in_text:
        return PlainText(target, **how)
    return SubmitMiddleware(target, schema_of(ends), **how,
                            handoff=on.handoff and isinstance(spec, WorkerSpec) and spec.handoff)
