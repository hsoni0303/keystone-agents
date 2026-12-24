"""Checks of your own, and the evaluators of other libraries. In a case's `checks:`

- `my_project.checks:says_sorry`: called with the `Conversation`; it returns True or False, words saying what is wrong
  (none: all is well), or a `Finding`;
- `{evaluator: {impl: "openevals:create_trajectory_match_evaluator", config: {...}}, outputs: messages, expected: ...}`:
  what openevals and LangSmith call an evaluator, called with `inputs`, `outputs` and `reference_outputs`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from keystone.core.errors import ConfigError
from keystone.core.plugins import build_impl, called, import_object
from keystone.core.strict import Strict
from keystone.evals.answers import Finding
from keystone.evals.conversation import Conversation
from keystone.judges.evaluator import evaluated


class Evaluator(Strict):
    """An evaluator with the signature openevals gave them."""

    evaluator: str | dict[str, Any] | Callable[..., Any]
    outputs: Literal["answer", "messages"] = "answer"
    """What it is given: the last answer's text, or the whole chat with its tool calls."""
    expected: Any = None
    at_least: float = 1.0
    """The score that passes, for one that gives a number."""

    def built(self) -> Callable[..., Any]:
        if isinstance(self.evaluator, dict):
            return build_impl(self.evaluator)  # type: ignore[no-any-return]
        return import_object(self.evaluator) if isinstance(self.evaluator, str) else self.evaluator


def _name(check: Any) -> str:
    return check if isinstance(check, str) else getattr(check, "__name__", type(check).__name__)


def _finding(name: str, said: Any) -> Finding:
    if isinstance(said, Finding):
        return said
    if said is None or isinstance(said, bool):
        return Finding(check=name, ok=said is not False)
    return Finding(check=name, ok=not said, said=str(said))


async def _evaluated(check: Evaluator, chat: Conversation) -> list[Finding]:
    said = await evaluated(
        check.built(), inputs="\n".join(t.asked for t in chat.turns), reference_outputs=check.expected,
        outputs=chat.messages() if check.outputs == "messages" else chat.turns[-1].text)
    return [Finding(check=one.key or _name(check.evaluator), ok=one.score is not None and one.score >= check.at_least,
                    said=one.comment or ("it gave no score" if one.score is None else "")) for one in said]


async def check_custom(check: Any, chat: Conversation) -> list[Finding]:
    if isinstance(check, dict):
        check = Evaluator.model_validate(check)
    if isinstance(check, Evaluator):
        return await _evaluated(check, chat)
    function = import_object(check) if isinstance(check, str) else check
    if not callable(function):
        raise ConfigError(f"{_name(check)} is no check: it can't be called")
    return [_finding(_name(check), await called(function, chat))]
