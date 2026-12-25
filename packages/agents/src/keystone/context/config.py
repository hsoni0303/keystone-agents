"""`context:` in keystone.yaml and per agent: the budget, set-aside, earlier-question and glossary knobs. Defaults
differ by agent kind; an agent's own `context:` overrides the project's."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from keystone.core.settings import deep_merge
from keystone.core.state import EDITING, SUBMITTING
from keystone.core.strict import Strict
from keystone.core.tokens import CHARS_PER_TOKEN
from keystone.core.views import SMALL_ROWS

Kind = Literal["worker", "orchestrator"]
OVER_TOKENS: dict[Kind, int] = {"worker": 12_000, "orchestrator": 25_000}
"""The largest result an agent is shown whole, where `offload.over_tokens` is left open."""
TERMS_TOLD: dict[Kind, int] = {"worker": 12, "orchestrator": 16}
"""Glossary terms that go with a question, where `glossary.top_k` is left open."""


class BudgetSettings(Strict):
    enabled: bool = Field(default=True, description="clear old results when a prompt fills up")
    reply_tokens: int = Field(32_768, gt=0, description="room kept for the reply; the prompt gets the rest")
    prompt_tokens: int = Field(157_286, gt=0, description="the most a prompt takes, however large the window: "
                                                          "answers get worse as a prompt grows")
    low_water_share: float = Field(2 / 3, gt=0, le=1, description="one event clears down to this share of the room")
    room_share: float = Field(0.5, ge=0, le=1, description="of the room above what can't be cleared, what an event "
                                                           "leaves to the question's results at least")
    keep: int | None = Field(default=None, description=(
        "latest results never cleared (default: 2 for an orchestrator, 3 for a worker)"))
    keep_reasoning: int = Field(default=1, description="latest messages whose reasoning is kept")
    exclude_tools: list[str] | None = Field(default=None, description=(
        "tools whose results are never cleared (default: those that end or ask)"))
    stub_text_chars: int = Field(default=2000, description="words kept of a cleared result")
    stub_figures_chars: int = Field(default=4000, description="figures kept of a cleared result, in characters")
    clear_inputs_over_chars: int = Field(default=300, description=(
        "a tool's argument longer than this goes with its result"))
    reminder: bool | None = Field(default=None, description=(
        "say what is still held once results were cleared (default: orchestrators)"))


class EarlierSettings(Strict):
    enabled: bool = Field(default=True, description="carry earlier questions as their answers, without the work")
    share: float = Field(0.12, gt=0, le=1, description="of the window, what all earlier questions take together")
    figures: int = Field(20, ge=0, description="the figures an answer gave that its record keeps as they read")
    strip_reasoning: bool = Field(default=True, description="leave out their reasoning")
    keep_tools: list[str] = Field(default_factory=lambda: ["ask_user"], description=(
        "tools whose questions and replies are kept with the answer"))


class OffloadSettings(Strict):
    enabled: bool = Field(default=True, description="set a large result aside and show a preview; `read_back` opens it")
    over_tokens: int | None = Field(default=None, description=(
        "larger ones are set aside (default: 25000 for an orchestrator, 12000 for a worker)"))
    list_rows: int = Field(default=3, description="rows of each list the preview shows")
    text_chars: int = Field(default=400, description="characters of each text it shows")
    depth: int = Field(default=4, description="levels it goes into")
    exclude_tools: list[str] = Field(
        default_factory=lambda: [*SUBMITTING, *EDITING, "hand_off", "ask_user", "read_back", "delegate",
                                 "run_plan", "manage_work", "skill"],
        description="tools whose results are never set aside")


class RecallSettings(Strict):
    enabled: bool = Field(default=True, description=(
        "list what earlier questions read, and bring one back with `recall`"))
    fresh_hours: float | None = Field(24, gt=0, description="an earlier read older than this is read again, not reused")
    args_shown: int = Field(3, ge=1, description="of a long list among a read's arguments, how many the index shows")


class SummarySettings(Strict):
    """Text summaries of what lies further back, by Deep Agents. Off by default: keystone's own handling (`earlier`,
    `budget`) keeps figures citable and asks no model."""

    enabled: bool = Field(default=False, description="write summaries")
    of: Literal["chat", "question"] = Field("chat", description=(
        "`chat`: the whole chat, in place of the earlier questions keystone carries whole (`recall` still brings "
        "one back); `question`: the running question's work only, beside them"))
    at_share: float = Field(0.8, gt=0, le=1, description="of a prompt's room, how full it is when a summary is made")
    keep_share: float = Field(0.2, gt=0, lt=1, description="of a prompt's room, the latest messages kept as they are")
    model: str | None = Field(None, description="the model that writes it (default: the agent's own)")
    prompt: str | None = Field(None, description="its own instructions, with `{messages}` where the messages go")


class GlossarySettings(Strict):
    top_k: int | None = Field(default=None, description=(
        "glossary terms added to a question (default: 16 for an orchestrator, 12 for a worker)"))
    define_tool: bool = Field(default=True, description="give agents the tool `define`")


class ContextConfig(Strict):
    count_with_server: bool = Field(default=True, description="count tokens with your own model server when it can")
    approx_chars_per_token: float = Field(default=CHARS_PER_TOKEN, description=(
        "characters taken as one token when no server counts"))
    budget: BudgetSettings = Field(default_factory=BudgetSettings, description=(
        "room for a prompt, and what is cleared from it"))
    earlier: EarlierSettings = Field(default_factory=EarlierSettings, description="how earlier questions are carried")
    offload: OffloadSettings = Field(default_factory=OffloadSettings, description="large results set aside")
    recall: RecallSettings = Field(default_factory=RecallSettings, description="earlier reads and answers brought back")
    glossary: GlossarySettings = Field(default_factory=GlossarySettings, description="the pack's terms")
    summary: SummarySettings = Field(default_factory=SummarySettings, description="text summaries by Deep Agents")
    small_list_rows: int = Field(default=SMALL_ROWS, description="a list of up to this many rows is shown whole")

    def for_kind(self, kind: Kind) -> ContextConfig:
        """This config with the kind's defaults filled where a knob was left open."""
        orchestrator = kind == "orchestrator"
        budget = self.budget.model_copy(update={
            "keep": self.budget.keep if self.budget.keep is not None else (2 if orchestrator else 3),
            "exclude_tools": self.budget.exclude_tools if self.budget.exclude_tools is not None else
            (["submit_answer", "edit_answer", "ask_user", "skill"] if orchestrator else
             ["submit_report", "edit_report", "ask_user", "skill"]),
            "reminder": self.budget.reminder if self.budget.reminder is not None else orchestrator,
        })
        offload = self.offload.model_copy(update={
            "over_tokens": self.offload.over_tokens or OVER_TOKENS[kind]})
        glossary = self.glossary.model_copy(update={"top_k": self.glossary.top_k or TERMS_TOLD[kind]})
        return self.model_copy(update={"budget": budget, "offload": offload, "glossary": glossary})

    def merged(self, overrides: dict[str, Any] | None) -> ContextConfig:
        """This config with an agent's `context:` mapping laid over it."""
        if not overrides:
            return self
        return ContextConfig.model_validate(deep_merge(self.model_dump(exclude_unset=True), overrides))
