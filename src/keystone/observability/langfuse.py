"""What Langfuse is told beside the traces it gets over OTLP: scores of answers, and which old traces to delete. Its
public API (cloud.langfuse.com/generated/api/openapi.yml), in the form of today and in that of older servers."""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

import httpx

from keystone.core.answers import AnswerRecord, Score
from keystone.core.results import utcnow
from keystone.observability.answers import Answers
from keystone.observability.config import LangfuseConfig
from keystone.observability.masking import Masks

log = logging.getLogger("keystone.observability")
SCORES, TRACES, OBSERVATIONS = "/api/public/scores", "/api/public/traces", "/api/public/v2/observations"
BATCH = 50
"""Scores, or traces to delete, in one request."""
PAGE, OLDER_PAGE = 1000, 100
"""The most each list gives at once."""
ANOTHER_FORM = (400, 404, 405, 422, 501)
"""How an older server answers a request in the form of today."""


class Langfuse:
    def __init__(self, config: LangfuseConfig, masks: Masks, *, environment: str | None = None,
                 is_traced: Callable[[str], bool] = lambda _: True, transport: httpx.AsyncBaseTransport | None = None
                 ) -> None:
        self.config, self.masks, self.environment = config, masks, environment
        self.is_traced = is_traced
        """Whether a run, by its trace's id, was sent there at all."""
        self._transport = transport
        self._one_by_one = False
        """An older server takes one score a request."""

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[httpx.AsyncClient]:
        key = self.config.public_key.get_secret_value(), self.config.secret_key.get_secret_value()
        async with httpx.AsyncClient(base_url=self.config.host.rstrip("/"), auth=key, timeout=self.config.timeout,
                                     transport=self._transport) as client:
            yield client

    # scores

    async def send_scores(self, answers: Answers) -> int:
        """Send on what people and judges said since the last time; how many scores. What can't be sent now stays for
        the next time."""
        store, sent = await answers.store(), 0
        async with self._client() as client:
            while waiting := await store.to_send(BATCH):
                await self._send(client, waiting)
                for _, score in waiting:
                    await store.sent(score)
                sent += len(waiting)
        return sent

    async def _send(self, client: httpx.AsyncClient, waiting: list[tuple[AnswerRecord, Score]]) -> None:
        known = [(answer, score) for answer, score in waiting if self.is_traced(answer.trace_id)]
        for _, score in known:
            if score.withdrawn:
                gone = await client.delete(f"{SCORES}/{_id(score)}")
                if gone.status_code != 404:
                    gone.raise_for_status()
        bodies = [self._body(answer, score) for answer, score in known if not score.withdrawn]
        if bodies and not self._one_by_one:
            answered = await client.post(SCORES, json=bodies)
            self._one_by_one = answered.status_code in ANOTHER_FORM
            if not self._one_by_one:
                answered.raise_for_status()
                if answered.status_code == 207:  # it says not to send these again
                    log.warning("Langfuse refused %s score(s)", answered.json().get("rejected"))
                return
        for body in bodies:
            answered = await client.post(SCORES, json=body)
            if answered.status_code in ANOTHER_FORM:
                log.warning("Langfuse refused the score %s (%d)", body["name"], answered.status_code)
                continue
            answered.raise_for_status()

    def _body(self, answer: AnswerRecord, score: Score) -> dict[str, Any]:
        """A score sent again under its id and first time takes the place of the one there."""
        body = {"id": _id(score), "traceId": answer.trace_id, "name": score.name, "value": score.value,
                "dataType": "BOOLEAN", "timestamp": score.at.isoformat(),
                "environment": self.environment, "metadata": {"source": score.source, "judge": score.by}}
        if self.config.content and not answer.incognito:
            words = [*score.reasons, score.comment]
            body["comment"] = self.masks.text("; ".join(filter(None, words))) or None
        return {name: value for name, value in body.items() if value is not None}

    # keeping no longer than wanted

    async def forget_old(self, now: datetime | None = None) -> int:
        """Delete the project's traces older than `keep_days`, those of this `environment` if the app has one; how
        many. They are found by their observations, for a run whose server died has no root there. All are listed
        before the first is deleted: Langfuse deletes later, and would list them again."""
        if self.config.keep_days is None:
            return 0
        before = ((now or utcnow()) - timedelta(days=self.config.keep_days)).isoformat()
        async with self._client() as client:
            old = list(dict.fromkeys(await self._old(client, before)))
            for i in range(0, len(old), BATCH):
                (await client.request("DELETE", TRACES, json={"traceIds": old[i:i + BATCH]})).raise_for_status()
        return len(old)

    async def _old(self, client: httpx.AsyncClient, before: str) -> list[str]:
        asks: dict[str, Any] = {"environment": self.environment} if self.environment else {}
        found: list[str] = []
        cursor = None
        while True:
            asks |= {"cursor": cursor} if cursor else {}
            page = await client.get(OBSERVATIONS, params=asks | {
                "toStartTime": before, "fields": "core", "limit": PAGE})
            if page.status_code in ANOTHER_FORM and cursor is None:
                return await self._old_by_trace(client, asks | {
                    "toTimestamp": before, "fields": "core", "limit": OLDER_PAGE})
            said = page.raise_for_status().json()
            found += [one["traceId"] for one in said["data"] if one.get("traceId")]
            if not (cursor := (said.get("meta") or {}).get("cursor")):
                return found

    @staticmethod
    async def _old_by_trace(client: httpx.AsyncClient, asks: dict[str, Any]) -> list[str]:
        """The list an older server has."""
        found: list[str] = []
        page = pages = 1
        while page <= pages:
            said = (await client.get(TRACES, params=asks | {"page": page})).raise_for_status().json()
            found += [one["id"] for one in said["data"]]
            page, pages = page + 1, (said.get("meta") or {}).get("totalPages") or 1
        return found


def _id(score: Score) -> str:
    return uuid.uuid5(uuid.NAMESPACE_OID, f"{score.run_id}:{score.name}").hex
