"""How the server says no: a status, a code a client can act on, the reason in words, and `fix`: how to go on, null
where nothing is known. Every refusal has this one shape: `{"detail": {"code", "reason", "fix", ...}}`."""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as AnyHTTPException

from keystone.core.errors import KeystoneError, NotFoundError, PermissionDeniedError
from keystone.models import ModelUnavailableError
from keystone.storage import StorageError

log = logging.getLogger("keystone.server")

RETRY_S = 30
"""When to try again what a model server or the database kept from being done."""


class Refused(HTTPException):
    """A request the server won't act on. `more` goes beside the code and the reason (the run to follow instead)."""

    def __init__(self, status: int, code: str, reason: str, *, fix: str | None = None, retry_after: int | None = None,
                 headers: dict[str, str] | None = None, **more: Any) -> None:
        again = {"Retry-After": str(retry_after)} if retry_after else {}
        super().__init__(status_code=status, detail={"code": code, "reason": reason, "fix": fix, **more},
                         headers={**(headers or {}), **again} or None)
        self.code, self.reason = code, reason


def refusal(exc: KeystoneError, status: int = 422, **more: Any) -> Refused:
    """One of keystone's own errors as a refusal. What is not there is 404 wherever it is asked for."""
    return Refused(404 if isinstance(exc, NotFoundError) else status, exc.code, exc.message, fix=exc.fix, **more)


def refuse_with(app: FastAPI, status: int, *errors: type[KeystoneError]) -> None:
    """Answer these errors with this status, whichever route raises them. A subclass may have a status of its own."""
    async def answer(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, KeystoneError)
        return await http_exception_handler(request, refusal(exc, status))

    for error in errors:
        app.add_exception_handler(error, answer)


async def say_no(request: Request, exc: Exception) -> Response:
    """Any HTTP error, in the one shape: also those that say no more than a few words (an unknown path, an auth
    provider of the project)."""
    assert isinstance(exc, AnyHTTPException)
    if isinstance(exc.detail, str):
        code = HTTPStatus(exc.status_code).name.lower() if exc.status_code in HTTPStatus else "refused"
        exc = Refused(exc.status_code, code, exc.detail, headers=dict(exc.headers or {}))
    return await http_exception_handler(request, exc)


async def malformed(request: Request, exc: Exception) -> Response:
    """A request of the wrong form: what is wrong, each with its place (`body.where.0`), under `problems`."""
    assert isinstance(exc, RequestValidationError)
    problems = [{"where": ".".join(map(str, e["loc"])), "reason": e["msg"]} for e in exc.errors()]
    reason = "; ".join(f"{p['where']}: {p['reason']}" for p in problems[:3])
    return await http_exception_handler(request, Refused(422, "request.malformed", reason, problems=problems))


def no_model() -> Refused:
    return Refused(503, ModelUnavailableError.code, "the model server isn't answering; try again shortly",
                   retry_after=RETRY_S)


async def _no_model(request: Request, _: Exception) -> Response:
    return await http_exception_handler(request, no_model())


async def _no_storage(request: Request, exc: Exception) -> Response:
    log.error("the storage failed", exc_info=exc)
    return await http_exception_handler(request, Refused(
        503, StorageError.code, "what this server keeps can't be reached; try again shortly", retry_after=RETRY_S))


def refuse_alike(app: FastAPI) -> None:
    """Whatever goes wrong in a route is answered in the one shape."""
    refuse_with(app, 404, NotFoundError)
    refuse_with(app, 403, PermissionDeniedError)
    app.add_exception_handler(AnyHTTPException, say_no)
    app.add_exception_handler(RequestValidationError, malformed)
    app.add_exception_handler(ModelUnavailableError, _no_model)
    app.add_exception_handler(StorageError, _no_storage)


def checked_text(text: str, most: int) -> str:
    """What a person wrote, within the length one question may have: a longer one is refused, never cut."""
    text = text.strip()
    if not text:
        raise Refused(422, "question.empty", "there is no text")
    if len(text) > most:
        raise Refused(422, "question.too_long", f"a question may have {most:,} characters; this one has {len(text):,}")
    return text


async def body_within(request: Request, most: int, code: str, what: str) -> bytes:
    """The request's body, refused as soon as it is larger than `most`."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > most:
            raise Refused(413, code, f"{what} may have {most:,} bytes")
    return bytes(data)
