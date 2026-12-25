"""What can go wrong with a model call, said in words a person can use, and whether asking again can help. Every reply
passes here too (`check_whole`): one that ended before it was whole, or that the model declined to give, reads like an
answer and isn't one.

What each ending leads to: a full window makes room and asks once more, where an agent has old results to clear
(`keystone.context.budget`); a call that came out broken is asked for once more; a cut at `max_tokens` and a refusal are
told to the person, since the same request would meet the same end."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langchain_core.exceptions import ContextOverflowError, ModelError, ModelRefusalError
from langchain_core.messages import AIMessage

from keystone.core.errors import KeystoneError
from keystone.core.http import RETRY_STATUSES, is_transient

ENDINGS = {
    "length": {"length", "max_tokens", "max_output_tokens", "model_length"},
    "context_exceeded": {"context_exceeded", "model_context_window_exceeded"},
    "refusal": {"refusal", "content_filter", "content_filtered", "guardrail_intervened", "safety", "blocklist",
                "prohibited_content", "recitation", "spii"},
    "error": {"error", "abort", "malformed_function_call", "malformed_response", "malformed_tool_use",
              "malformed_model_output", "schema_enforcement_failed"},
}
"""How replies end that are not whole, by LangChain's word for it (`normalized_finish_reason`), with the providers' own
words for integrations that don't give that."""
SAID_IN = ("normalized_finish_reason", "finish_reason", "stop_reason", "stopReason")
IN_STREAM = {"overloaded_error": 529, "rate_limit_error": 429, "timeout_error": 504, "api_error": 500}
"""A failure told inside a stream that began well, by the status it has elsewhere."""


class ModelFailedError(KeystoneError):
    """A model call that gave no usable reply."""

    code = "model.failed"


class ModelUnavailableError(ModelFailedError):
    code = "model.unavailable"


class ContextFullError(ModelFailedError, ContextOverflowError):
    """LangChain's own error too, so that whoever makes room on it does so here."""

    code = "model.context_full"


class ReplyCutError(ModelFailedError):
    code = "model.reply_cut"
    used: int | None = None
    """The tokens of prompt and reply together, where the server says."""


class ReplyBrokenError(ModelFailedError):
    """A reply whose call or form came out so that its server couldn't read it."""

    code = "model.reply_broken"


class ModelRefusedError(ModelFailedError, ModelRefusalError):
    """The model, or a filter before it, declined to answer."""

    code = "model.refused"


class ReplyStalledError(TimeoutError):
    """A reply that had begun and then said nothing more for a long time, though its connection stayed open."""


def _status(exc: BaseException) -> int | None:
    found = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if found == 200:
        inner = _body(exc).get("error")
        return IN_STREAM.get(str(inner.get("type"))) if isinstance(inner, Mapping) else None
    return found if isinstance(found, int) else None


def _body(exc: BaseException) -> Mapping[str, Any]:
    body = getattr(exc, "body", None)
    return body if isinstance(body, Mapping) else {}


def _may_pass(exc: Exception) -> bool:
    """Whether a failure may be over a moment later."""
    if isinstance(exc, ModelError) and exc.is_retryable:
        return True
    status = _status(exc)
    return is_transient(exc) or (status is not None and (status in RETRY_STATUSES or status >= 500))


def tries_left(exc: Exception, tried: int, retries: int) -> bool:
    """Whether to ask again: a server that can't be reached or is busy, up to `retries` times; one that answers with a
    fault of its own (500) once, since the same request mostly meets the same fault, and so for a reply that came out
    broken. A refused request never."""
    status = _status(exc)
    if isinstance(exc, ReplyBrokenError) or (status is not None and status >= 500 and status not in RETRY_STATUSES):
        return tried <= min(1, retries)
    if status is not None and status not in RETRY_STATUSES:
        return False
    return _may_pass(exc) and tried <= retries


def retry_after(exc: Exception) -> float | None:
    """The seconds a busy server asks to be left alone."""
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    try:
        return max(0.0, float(headers.get("retry-after", "")))
    except ValueError:  # none, or a date
        return None


def _is_overflow(exc: Exception) -> bool:
    if isinstance(exc, ContextOverflowError):
        return True
    # vLLM names the field it refused; LangChain knows only OpenAI's own wording of this
    body = _body(exc)
    inner = body.get("error")
    return _status(exc) == 400 and "input_tokens" in (
        body.get("param"), inner.get("param") if isinstance(inner, Mapping) else None)


def is_reasoning_refused(exc: Exception) -> bool:
    """Whether Claude refused its own earlier reasoning because what stood before it has changed. Its documentation
    says to tell it by these words: there is no code for it."""
    return "bound to a different conversation" in str(exc)


def is_choice_refused(exc: Exception) -> bool:
    """Whether a model refused to be made to call a tool."""
    return _status(exc) == 400 and "tool_choice" in str(exc)


def context_full() -> ContextFullError:
    return ContextFullError("the work on this question filled the model's context window (the model's limit, not a "
                            "data source's)", fix="ask for less at once: a shorter period, or one part at a time")


def named(exc: Exception) -> Exception:
    """The failure as the caller is told it; an error of any other kind as it is."""
    if isinstance(exc, ModelFailedError):
        return exc
    if _is_overflow(exc):
        return context_full()
    if isinstance(exc, ModelRefusalError):
        return _refused()
    return ModelUnavailableError("the model server doesn't answer now", fix="ask again in a moment") \
        if _may_pass(exc) else exc


def _refused() -> ModelRefusedError:
    return ModelRefusedError("the model declined to answer this (its provider's rules, not a fault of the app)",
                             fix="put the question another way, or leave out the part it may have declined")


def _declined(message: AIMessage) -> bool:
    """Some providers end a refusal like any other reply and say it apart."""
    parts = message.content if isinstance(message.content, list) else []
    return bool(message.additional_kwargs.get("refusal")
                or any(isinstance(p, Mapping) and p.get("type") == "refusal" for p in parts))


def ending(message: AIMessage) -> str | None:
    """How a reply that isn't whole ended (`ENDINGS`); None: it is whole."""
    if _declined(message):
        return "refusal"
    about: Mapping[str, Any] = message.response_metadata or {}
    said = {str(about[key]).casefold() for key in SAID_IN if about.get(key)}
    said.add(str((about.get("incomplete_details") or {}).get("reason")).casefold())  # OpenAI's Responses
    return next((kind for kind, words in ENDINGS.items() if words & said), None)


def check_whole(message: AIMessage) -> None:
    """Refuse a reply that is not the whole of one: half an answer reads like a whole one."""
    how = ending(message)
    if how == "context_exceeded":
        raise context_full()
    if how == "refusal":
        raise _refused()
    if how == "error":
        raise ReplyBrokenError("the model's reply came out broken", fix="ask again")
    if how == "length":
        cut = ReplyCutError("the model's reply was cut off before it finished: it reached the end of the context "
                            "window, or the model's `max_tokens`", fix="ask for less at once, or raise max_tokens")
        cut.used = message.usage_metadata["total_tokens"] if message.usage_metadata else None
        raise cut
