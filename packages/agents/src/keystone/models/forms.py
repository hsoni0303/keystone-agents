"""A model's reply with a form. One that comes in plain words, or with something wrong in it, is asked for again."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, TypeVar, cast

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import PydanticToolsParser
from langchain_core.runnables import RunnableConfig
from langgraph.constants import TAG_NOSTREAM
from pydantic import BaseModel, ValidationError

from keystone.core.fencing import fence
from keystone.core.principal import Effort
from keystone.core.tooling import problems_said
from keystone.models.arguments import decode, repair_json
from keystone.models.config import Priority
from keystone.models.factory import calls_for
from keystone.models.failures import ModelFailedError, check_whole, is_choice_refused
from keystone.models.protocols import ModelProvider

R = TypeVar("R", bound=BaseModel)
TRIES = 3
"""Replies asked for until one is the form."""
CALL_IT = "Reply by calling {form}, with all its fields and nothing beside it."
LONGEST_WORDS = 2_000
"""Of a reply in plain words, which is not the form: enough to recognise it."""


async def reply(models: ModelProvider, model: str | None, task: str, said: str, form: type[R], *, person: str,
                effort: Effort | None = None, priority: Priority = "interactive") -> R:
    """The model's reply as a `form`. `person`: whose turn it takes in the queue; `priority`: before or behind
    whom."""
    asks = _asking(models.get(model, effort), form)
    calls = replace(calls_for(models, model), priority=priority)
    asked, wrong = said, ""

    async def ask() -> dict[str, Any]:
        got = await asks([SystemMessage(task), HumanMessage(asked)])
        check_whole(got["raw"])
        return got

    for _ in range(TRIES):
        got = await calls.ask(ask, person=person)
        if isinstance(got["parsed"], form):
            return got["parsed"]
        if (read := _read_again(got["raw"], form)) is not None:
            return read
        wrong = _wrong(got["parsing_error"], form)
        asked = (f"{said}\n\nYou have replied to this before, and it could not be used: {wrong}. Reply again, with the "
                 f"whole of {form.__name__}. What you had sent:\n{fence(_sent(got['raw']), 'your reply')}")
    raise ModelFailedError(f"the model gave no {form.__name__}: {wrong}")


def _asking(model: BaseChatModel, form: type[BaseModel]) -> Callable[[list[BaseMessage]], Awaitable[dict[str, Any]]]:
    """Asks with the form as a tool the model must call, or, once it refused to be made to, is only told to."""
    quiet: RunnableConfig = {"tags": [TAG_NOSTREAM]}
    must = True

    async def ask(messages: list[BaseMessage]) -> dict[str, Any]:
        nonlocal must
        if must:
            made = model.with_structured_output(form, method="function_calling", include_raw=True)
            try:
                return cast("dict[str, Any]", await made.ainvoke(messages, config=quiet))
            except OutputParserException:  # LangChain knew that it can't be made to, and it didn't call
                must = False
            except Exception as exc:
                if not is_choice_refused(exc):
                    raise
                must = False
        raw = await model.bind_tools([form]).ainvoke([*messages, HumanMessage(CALL_IT.format(form=form.__name__))],
                                                     config=quiet)
        try:
            return {"raw": raw, "parsed": PydanticToolsParser(tools=[form], first_tool_only=True).invoke(raw),
                    "parsing_error": None}
        except (OutputParserException, ValidationError) as exc:
            return {"raw": raw, "parsed": None, "parsing_error": exc}

    return ask


def _read_again(raw: Any, form: type[R]) -> R | None:
    """The form as the model meant it, where its lists came as text or its JSON has a slip: asking once more takes as
    long as the first time."""
    for called in (*raw.tool_calls, *raw.invalid_tool_calls):
        try:
            args = called["args"] if isinstance(called["args"], dict) else repair_json(called["args"] or "")
            if called["name"] == form.__name__ and isinstance(args, dict):
                return form.model_validate(decode(args, form.model_json_schema()))
        except ValueError:  # pydantic's is one too
            continue
    return None


def _wrong(error: BaseException | None, form: type[BaseModel]) -> str:
    if isinstance(error, ValidationError):
        return problems_said(error, form.__name__)
    return f"it did not call {form.__name__} with fields that can be read"


def _sent(raw: Any) -> str:
    """What the model replied, as far as it is worth showing again."""
    for called in (*raw.tool_calls, *raw.invalid_tool_calls):
        args = called["args"]
        return args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
    return str(raw.text)[:LONGEST_WORDS]
