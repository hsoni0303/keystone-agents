"""keystone.context: what goes into each prompt. A stable-prefix system prompt, a running budget that clears to
stubs and re-applies its clearings, large results set aside with `read_back`, earlier questions as one record each, and
per-question material placed after the question."""

from keystone.context.after_question import (
    AfterQuestion,
    Provider,
    earlier_questions,
    glossary_provider,
    place,
    the_day,
)
from keystone.context.budget import ContextBudget, apply_clearings, marks
from keystone.context.config import (
    BudgetSettings,
    ContextConfig,
    EarlierSettings,
    GlossarySettings,
    OffloadSettings,
    RecallSettings,
    SummarySettings,
)
from keystone.context.counting import ApproxCounter, PrefilteredCounter, PromptCounter, ServerCounter
from keystone.context.earlier import EarlierTurns, carry, with_earlier
from keystone.context.glossary import GlossaryIndex, GlossarySearch, describe, term_index
from keystone.context.offload import Offload, read_back_tool, read_back_value
from keystone.context.prompts import BASE_PROMPTS, PromptParts, assemble, read_prompt
from keystone.context.recall import Turn, recall_index, recall_tool, why_not
from keystone.context.stubs import make_stub, preview, result_ids

__all__ = [
    "BASE_PROMPTS",
    "AfterQuestion",
    "ApproxCounter",
    "BudgetSettings",
    "ContextBudget",
    "ContextConfig",
    "EarlierSettings",
    "EarlierTurns",
    "GlossaryIndex",
    "GlossarySearch",
    "GlossarySettings",
    "Offload",
    "OffloadSettings",
    "PrefilteredCounter",
    "PromptCounter",
    "PromptParts",
    "Provider",
    "RecallSettings",
    "ServerCounter",
    "SummarySettings",
    "Turn",
    "apply_clearings",
    "assemble",
    "carry",
    "describe",
    "earlier_questions",
    "glossary_provider",
    "make_stub",
    "marks",
    "place",
    "preview",
    "read_back_tool",
    "read_back_value",
    "read_prompt",
    "recall_index",
    "recall_tool",
    "result_ids",
    "term_index",
    "the_day",
    "why_not",
    "with_earlier",
]
