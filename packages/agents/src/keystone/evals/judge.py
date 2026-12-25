"""A model as judge, for what code can't check: one plain statement at a time, met or not met, with its reason first.
A judge is measured before it is trusted: `keystone eval calibrate` compares it with what people said."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from keystone.core.fencing import fence
from keystone.core.strict import Strict
from keystone.judges.asking import Grade, judging, mark_of
from keystone.models import ModelProvider, reply

TASK = judging(
    "You check whether a conversation between a person and an assistant meets one criterion.",
    'Where "What is true" is given, it is right, and an answer that says otherwise is wrong. The same figure written '
    "in another way, or rounded, is the same.")


class Judged(Strict):
    """What a judge is asked about."""

    criterion: str
    conversation: str
    truth: Any = None


@runtime_checkable
class Judge(Protocol):
    """Bring your own with `evals: {judge: {impl: pkg.mod:Judge}}`."""

    async def grade(self, item: Judged) -> Grade: ...

    def fingerprint(self) -> str:
        """The same for a judge that judges the same way: what it was measured at holds only for that one."""
        ...


class ModelJudge:
    def __init__(self, models: ModelProvider, model: str | None = None, task: str = TASK) -> None:
        self.models, self.model, self.task = models, model, task

    async def grade(self, item: Judged) -> Grade:
        truth = "" if item.truth is None else f"\n\nWhat is true: {item.truth}"
        return await reply(self.models, self.model, self.task, f"Criterion: {item.criterion}{truth}\n\n"
                           + fence(item.conversation, "conversation", "conversation"), Grade, person="evals")

    def fingerprint(self) -> str:
        return mark_of(self.models, self.model, self.task)
