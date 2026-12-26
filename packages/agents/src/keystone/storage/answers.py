"""Where answers and their scores are kept for people who look at them later, in this process or in Postgres."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Protocol

from pydantic import BaseModel

from keystone.core.answers import AnswerRecord, Score
from keystone.core.results import utcnow
from keystone.storage.database import Storage
from keystone.storage.shared import PAGE, Place, as_json, newest, paged

LEASE = timedelta(minutes=10)
"""How long whoever took answers to grade has for them; after it another may take them."""
TRIES = 3
"""How often one answer is taken: a judge that fails on it each time is asked no more."""


class Marks(BaseModel):
    """How many answers there were, how many a person or a judge said something of, and how many of these are bad."""

    answers: int = 0
    marked: int = 0
    bad: int = 0


class AnswerStore(Protocol):
    async def keep(self, answer: AnswerRecord) -> None:
        """Keep it, in place of what was kept of that run before."""
        ...

    async def find(self, thread: str, id: str) -> AnswerRecord | None:
        """The chat's answer of that run id, or that one of its `names`."""
        ...

    async def by_support(self, support: str) -> AnswerRecord | None: ...

    async def score(self, score: Score) -> None:
        """Keep it, in place of the one of that name and with that one's `at`. Nothing when the answer is gone."""
        ...

    async def scores(self, run_ids: Sequence[str]) -> list[Score]:
        """All scores of these answers, the oldest first, without those withdrawn."""
        ...

    async def of_chat(self, thread: str) -> list[AnswerRecord]:
        """The oldest first."""
        ...

    async def bad(self, workspace: str, *, sent_back: bool = False, limit: int = PAGE, after: Place | None = None
                  ) -> list[AnswerRecord]:
        """Those with a score that is not good, the newest first. `sent_back`: and those a check sent back."""
        ...

    async def marks(self, agent: str, since: datetime, until: datetime) -> Marks:
        """How the agent's answers of that time did."""
        ...

    async def take_due(self, most: int) -> list[AnswerRecord]:
        """The oldest that rules still have to grade. Nobody else is given them until `LEASE` is over."""
        ...

    async def graded(self, run_id: str, left: Sequence[str]) -> None:
        """These rules are still due, once whoever has it must have given up; none: it is done with, and so is what the
        answer had read."""
        ...

    async def to_send(self, most: int) -> list[tuple[AnswerRecord, Score]]:
        """Scores nobody outside was told of yet, the oldest first."""
        ...

    async def sent(self, score: Score) -> None:
        """This very score was told, and a withdrawn one is done with; one that replaced it meanwhile was not."""
        ...

    async def leave_chat(self, thread: str) -> None:
        """The chat is deleted, and its answers with it."""
        ...

    async def tidy(self, before: datetime) -> int:
        """Delete older ones; how many."""
        ...


class AnswersHere:
    """Answers kept in this process."""

    def __init__(self, most: int = 5_000) -> None:
        self.most = most
        self._answers: dict[str, AnswerRecord] = {}
        self._scores: dict[tuple[str, str], Score] = {}
        self._sent: set[tuple[str, str]] = set()
        self._taken: dict[str, tuple[datetime, int]] = {}

    def _drop(self, run_ids: Sequence[str]) -> None:
        gone = set(run_ids)
        self._answers = {id: a for id, a in self._answers.items() if id not in gone}
        self._scores = {key: s for key, s in self._scores.items() if key[0] not in gone}
        self._sent = {key for key in self._sent if key[0] not in gone}
        self._taken = {id: t for id, t in self._taken.items() if id not in gone}

    async def keep(self, answer: AnswerRecord) -> None:
        self._answers[answer.run_id] = answer
        if len(self._answers) > self.most:
            self._drop([next(iter(self._answers))])

    async def find(self, thread: str, id: str) -> AnswerRecord | None:
        found = [a for a in self._answers.values() if a.thread == thread and (a.run_id == id or id in a.names)]
        return max(found, key=lambda a: a.created_at, default=None)

    async def by_support(self, support: str) -> AnswerRecord | None:
        return next((a for a in self._answers.values() if a.support == support), None)

    async def score(self, score: Score) -> None:
        if score.run_id in self._answers:
            key = (score.run_id, score.name)
            before = self._scores.get(key, score)
            self._scores[key] = score.model_copy(update={"at": before.at})
            self._sent.discard(key)

    async def scores(self, run_ids: Sequence[str]) -> list[Score]:
        return sorted((s for s in self._scores.values() if s.run_id in set(run_ids) and not s.withdrawn),
                      key=lambda s: s.at)

    async def of_chat(self, thread: str) -> list[AnswerRecord]:
        return sorted((a for a in self._answers.values() if a.thread == thread), key=lambda a: a.created_at)

    async def bad(self, workspace: str, *, sent_back: bool = False, limit: int = PAGE, after: Place | None = None
                  ) -> list[AnswerRecord]:
        bad = {s.run_id for s in self._scores.values() if not (s.good or s.withdrawn)}
        return paged((a for a in self._answers.values() if a.workspace == workspace and (
            a.run_id in bad or (sent_back and a.sent_back))),
                     lambda a: (a.created_at, a.run_id), limit, after)

    async def marks(self, agent: str, since: datetime, until: datetime) -> Marks:
        those = {a.run_id for a in self._answers.values() if a.agent == agent and since <= a.created_at < until}
        said = [s for s in self._scores.values() if s.run_id in those and not s.withdrawn]
        return Marks(answers=len(those), marked=len({s.run_id for s in said}),
                     bad=len({s.run_id for s in said if not s.good}))

    async def take_due(self, most: int) -> list[AnswerRecord]:
        now, never = utcnow(), (datetime.min.replace(tzinfo=utcnow().tzinfo), 0)
        due = [a for a in self._answers.values() if a.due and self._taken.get(a.run_id, never)[0] < now
               and self._taken.get(a.run_id, never)[1] < TRIES]
        taken = sorted(due, key=lambda a: a.created_at)[:most]
        for one in taken:
            self._taken[one.run_id] = (now + LEASE, self._taken.get(one.run_id, never)[1] + 1)
        return taken

    async def graded(self, run_id: str, left: Sequence[str]) -> None:
        if found := self._answers.get(run_id):
            self._answers[run_id] = found.model_copy(
                update={"due": list(left)} | ({} if left else {"evidence": ""}))

    async def to_send(self, most: int) -> list[tuple[AnswerRecord, Score]]:
        waiting = [s for key, s in self._scores.items() if key not in self._sent]
        return [(self._answers[s.run_id], s) for s in sorted(waiting, key=lambda s: s.changed_at)[:most]]

    async def sent(self, score: Score) -> None:
        if self._scores.get((score.run_id, score.name)) == score:
            self._sent.add((score.run_id, score.name))
            if score.withdrawn:
                del self._scores[score.run_id, score.name]

    async def leave_chat(self, thread: str) -> None:
        self._drop([a.run_id for a in self._answers.values() if a.thread == thread])

    async def tidy(self, before: datetime) -> int:
        old = [a.run_id for a in self._answers.values() if a.created_at < before]
        self._drop(old)
        return len(old)


COLUMNS = "owner, workspace, thread, names, support, due, body, created_at"
# ruff: noqa: S608 - the only text put into these queries is COLUMNS and fixed conditions


class LastingAnswers:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    async def keep(self, answer: AnswerRecord) -> None:
        await self.storage.do(
            f"INSERT INTO keystone_answer (run_id, {COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            f"ON CONFLICT (run_id) DO UPDATE SET ({COLUMNS}) = "
            f"({', '.join(f'EXCLUDED.{name}' for name in COLUMNS.split(', '))})",
            (answer.run_id, answer.owner, answer.workspace, answer.thread, answer.names, answer.support, answer.due,
             as_json(answer), answer.created_at))

    async def find(self, thread: str, id: str) -> AnswerRecord | None:
        return await self._one("thread = %s AND (run_id = %s OR %s = ANY(names)) ORDER BY created_at DESC LIMIT 1",
                               (thread, id, id))

    async def by_support(self, support: str) -> AnswerRecord | None:
        return await self._one("support = %s LIMIT 1", (support,))

    async def score(self, score: Score) -> None:
        await self.storage.do(
            "INSERT INTO keystone_score (run_id, name, good, withdrawn, body, at, changed_at) "
            "SELECT run_id, %s, %s, %s, %s, %s, %s "
            "FROM keystone_answer WHERE run_id = %s ON CONFLICT (run_id, name) DO UPDATE SET "
            "(good, withdrawn, body, changed_at, sent) = (EXCLUDED.good, EXCLUDED.withdrawn, EXCLUDED.body, "
            "EXCLUDED.changed_at, false)",
            (score.name, score.good, score.withdrawn, as_json(score), score.at, score.changed_at, score.run_id))

    async def scores(self, run_ids: Sequence[str]) -> list[Score]:
        rows = await self.storage.rows("SELECT body AS score, at FROM keystone_score WHERE run_id = ANY(%s) "
                                       "AND NOT withdrawn ORDER BY at", (list(run_ids),))
        return [_score(row) for row in rows]

    async def of_chat(self, thread: str) -> list[AnswerRecord]:
        return await self._all("thread = %s ORDER BY created_at", (thread,))

    async def bad(self, workspace: str, *, sent_back: bool = False, limit: int = PAGE, after: Place | None = None
                  ) -> list[AnswerRecord]:
        page, place = newest("created_at", limit, after, id="run_id")
        return await self._all(
            "workspace = %s AND (EXISTS (SELECT 1 FROM keystone_score s WHERE s.run_id = keystone_answer.run_id "
            "AND NOT s.good AND NOT s.withdrawn) OR (%s AND coalesce(body::jsonb->'sent_back', '[]') <> '[]'))"
            f"{page}", (workspace, sent_back, *place))

    async def marks(self, agent: str, since: datetime, until: datetime) -> Marks:
        (row,) = await self.storage.rows(
            "SELECT count(*) AS answers, count(s.run_id) AS marked, count(*) FILTER (WHERE s.bad) AS bad "
            "FROM keystone_answer a LEFT JOIN (SELECT run_id, bool_or(NOT good) AS bad FROM keystone_score "
            "WHERE NOT withdrawn GROUP BY run_id) s USING (run_id) "
            "WHERE a.body->>'agent' = %s AND a.created_at >= %s AND a.created_at < %s", (agent, since, until))
        return Marks(**row)

    async def take_due(self, most: int) -> list[AnswerRecord]:
        rows = await self.storage.rows(
            "UPDATE keystone_answer SET taken_until = now() + %s, tries = tries + 1 WHERE run_id IN ("
            "SELECT run_id FROM keystone_answer WHERE due <> '{}' AND tries < %s "
            "AND (taken_until IS NULL OR taken_until < now()) ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED) "
            "RETURNING body, due", (LEASE, TRIES, most))
        found = [_answer(row) for row in rows]
        return sorted(found, key=lambda a: a.created_at)

    async def graded(self, run_id: str, left: Sequence[str]) -> None:
        await self.storage.do("UPDATE keystone_answer SET due = %s, body = CASE WHEN %s THEN body "
                              "ELSE jsonb_set(body::jsonb, '{evidence}', '\"\"') END WHERE run_id = %s",
                              (list(left), bool(left), run_id))

    async def to_send(self, most: int) -> list[tuple[AnswerRecord, Score]]:
        rows = await self.storage.rows(
            "SELECT a.body, a.due, s.body AS score, s.at FROM keystone_score s JOIN keystone_answer a USING (run_id) "
            "WHERE NOT s.sent ORDER BY s.changed_at LIMIT %s", (most,))
        return [(_answer(row), _score(row)) for row in rows]

    async def sent(self, score: Score) -> None:
        what = "DELETE FROM keystone_score" if score.withdrawn else "UPDATE keystone_score SET sent = true"
        await self.storage.do(f"{what} WHERE run_id = %s AND name = %s AND changed_at = %s",
                              (score.run_id, score.name, score.changed_at))

    async def leave_chat(self, thread: str) -> None:
        await self.storage.do("DELETE FROM keystone_answer WHERE thread = %s", (thread,))

    async def tidy(self, before: datetime) -> int:
        return await self.storage.do("DELETE FROM keystone_answer WHERE created_at < %s", (before,))

    async def _all(self, where: str, values: tuple[Any, ...]) -> list[AnswerRecord]:
        return [_answer(row) for row in await self.storage.rows(
            f"SELECT body, due FROM keystone_answer WHERE {where}", values)]

    async def _one(self, where: str, values: tuple[Any, ...]) -> AnswerRecord | None:
        return next(iter(await self._all(where, values)), None)


def _answer(row: dict[str, Any]) -> AnswerRecord:
    return AnswerRecord.model_validate(row["body"] | {"due": row["due"]})


def _score(row: dict[str, Any]) -> Score:
    return Score.model_validate(row["score"] | {"at": row["at"]})
