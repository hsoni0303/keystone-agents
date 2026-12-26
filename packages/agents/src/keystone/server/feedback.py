"""What people think of their answers: `GET/PUT/DELETE /threads/{thread_id}/answers/{answer_id}/feedback` (a thumb with
a note), `POST .../problem` (something is wrong: gives a code to pass on), `GET /threads/{thread_id}/feedback` (what was
said in one chat). For the roles `observability.feedback.readers` names, `GET /review` lists the answers of their
workspace that a person or a judge found wrong, and `GET /review/{code}` has one with how it came about.

An answer goes by the id of its message in the chat, or by its run's."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field

from keystone.core.answers import AnswerRecord, FeedbackError, Score, for_review, said
from keystone.core.principal import Principal
from keystone.observability.answers import LONGEST_NOTE, Answers, Feedback
from keystone.server.capabilities import FEEDBACK, FEEDBACK_REVIEW, requires
from keystone.server.errors import refuse_with
from keystone.server.paging import Paged

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(FEEDBACK))]
Reader = Annotated[Principal, Depends(requires(FEEDBACK_REVIEW))]


class Problem(BaseModel):
    note: str = Field(default="", max_length=LONGEST_NOTE)


def _of_person(answer: AnswerRecord, scores: list[Score]) -> dict[str, Any]:
    """What a person said of their answer, by the ids their app knows it by."""
    return {"run_id": answer.run_id, "message_ids": answer.names, "code": answer.support,
            "scores": [said(s) for s in scores if s.source == "person"]}


def feedback_routes(app: FastAPI, keystone: Keystone) -> None:
    refuse_with(app, 422, FeedbackError)

    def book() -> Answers:
        answers: Answers = keystone.services["observability"].answers
        return answers

    @app.get("/threads/{thread_id}/feedback")
    async def of_chat(thread_id: str, person: Person) -> dict[str, Any]:
        """The answers of the chat that its person said something of."""
        found = await book().of_chat(person, thread_id)
        return {"answers": [_of_person(answer, scores) for answer, scores in found if scores]}

    @app.get("/threads/{thread_id}/answers/{answer_id}/feedback")
    async def read(thread_id: str, answer_id: str, person: Person) -> dict[str, Any]:
        answer = await book().one(person, thread_id, answer_id)
        return _of_person(answer, await book().scores([answer]))

    @app.put("/threads/{thread_id}/answers/{answer_id}/feedback")
    async def rate(thread_id: str, answer_id: str, body: Feedback, person: Person) -> dict[str, Any]:
        """A thumb, in place of the one given before."""
        return said(await book().rate(person, thread_id, answer_id, body))

    @app.delete("/threads/{thread_id}/answers/{answer_id}/feedback")
    async def withdraw(thread_id: str, answer_id: str, person: Person) -> dict[str, bool]:
        """All that was said of it is taken back."""
        return {"deleted": await book().withdraw(person, thread_id, answer_id)}

    @app.post("/threads/{thread_id}/answers/{answer_id}/problem")
    async def report(thread_id: str, answer_id: str, person: Person, body: Problem | None = None) -> dict[str, str]:
        """Something is wrong with it: the code whoever helps finds it by."""
        return {"code": await book().report(person, thread_id, answer_id, body.note if body else "")}

    @app.get("/review")
    async def review(reader: Reader, page: Paged, sent_back: bool = False) -> dict[str, Any]:
        """`sent_back`: also answers of which a check refused a draft; each names the checks."""
        found, more = await page.of(partial(book().bad, reader, sent_back=sent_back),
                                    lambda a: (a.created_at, a.run_id))
        scores = await book().scores(found)
        return {"answers": [for_review(a, [s for s in scores if s.run_id == a.run_id]) for a in found], "next": more}

    @app.get("/review/{code}")
    async def one(code: str, reader: Reader) -> dict[str, Any]:
        return await book().review(await book().by_support(reader, code))
