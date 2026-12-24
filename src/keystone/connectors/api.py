"""Calls to a provider's HTTP API with a person's token. A read may be tried again; what is handed over goes once, and
an answer that never came is told apart from a refusal."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time
from typing import Any
from urllib.parse import urlparse

import httpx

from keystone.connectors.protocols import Access
from keystone.core.addresses import on_site
from keystone.core.connectors import Busy, ConnectorError, Event, ExpiredError, UnsureError
from keystone.core.errors import NotFoundError
from keystone.core.http import client, request_with_retry


def bearer(access: Access) -> str:
    return f"Bearer {access.token}"


class Api:
    """`who`: the provider, as an error names it. `sign`: the Authorization header for some access. `also`: domains
    beside the base address's own that the API may refer to."""

    def __init__(self, who: str, base_url: str, transport: httpx.AsyncBaseTransport | None, *,
                 sign: Callable[[Access], str] = bearer, also: Sequence[str] = ()) -> None:
        self.who, self.base_url, self.transport = who, base_url.rstrip("/"), transport
        self.sign, self.also = sign, also

    def _http(self, access: Access) -> httpx.AsyncClient:
        return client(follow=False, transport=self.transport, headers={"Authorization": self.sign(access)})

    def _url(self, path: str) -> str:
        """`path`, or a whole address the API gave for the next page: the token goes nowhere else."""
        if not path.startswith("http"):
            return self.base_url + path
        there, here = urlparse(path), urlparse(self.base_url)
        if there[:2] != here[:2] and not (there.scheme == "https" and on_site(path, self.also)):
            raise ConnectorError(f"{self.who} named a page at another address")
        return path

    async def get(self, access: Access, path: str, **kwargs: Any) -> httpx.Response:
        return await self.asked(access, "GET", path, **kwargs)

    async def ask(self, access: Access, path: str, json: Any, **kwargs: Any) -> httpx.Response:
        """A question that is sent as a POST and changes nothing."""
        return await self.asked(access, "POST", path, json=json, **kwargs)

    async def asked(self, access: Access, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            async with self._http(access) as http:
                answer = await request_with_retry(http, method, self._url(path), **kwargs)
        except httpx.HTTPError as exc:
            raise ConnectorError(f"{self.who} can't be reached ({type(exc).__name__})", fix="try again later") from exc
        if answer.status_code == httpx.codes.UNAUTHORIZED:
            raise ExpiredError
        if answer.status_code == httpx.codes.NOT_FOUND:
            raise NotFoundError(f"{self.who} has no such item")
        if not answer.is_success:
            raise ConnectorError(f"{self.who} refused: {reason(answer)}")
        return answer

    async def hand_over(self, access: Access, path: str, *, method: str = "POST", **kwargs: Any) -> httpx.Response:
        """Once, whatever comes of it."""
        try:
            async with self._http(access) as http:
                answer = await http.request(method, self._url(path), **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise ConnectorError(f"{self.who} can't be reached ({type(exc).__name__})") from exc
        except httpx.HTTPError as exc:
            raise UnsureError(f"{self.who} took it and gave no answer ({type(exc).__name__})") from exc
        if answer.is_success:
            return answer
        if answer.status_code == httpx.codes.UNAUTHORIZED:
            raise ExpiredError
        if answer.status_code >= httpx.codes.INTERNAL_SERVER_ERROR or \
                answer.status_code == httpx.codes.REQUEST_TIMEOUT:
            raise UnsureError(f"{self.who} failed while it had it: {reason(answer)}")
        raise ConnectorError(f"{self.who} refused: {reason(answer)}")


def reason(answer: httpx.Response) -> str:
    """The status, and what the API says of it."""
    try:
        said = answer.json()["error"]
        said = said.get("message") or said.get("code") if isinstance(said, dict) else said
    except (ValueError, KeyError, TypeError):
        said = answer.reason_phrase
    return f"{answer.status_code} {' '.join(str(said).split())[:200]}"


def plain_words(text: str) -> list[str]:
    """Words to search for, without what a provider would take for an operator of its own."""
    return [w for word in re.sub(r"[^\w@.+'-]+", " ", text).split() if (w := word.strip("-'").lower())]


def only_own(account: str, people: Sequence[str], events: Sequence[Event]) -> list[Busy]:
    """When each of `people` isn't free, where no calendar can be seen but the account's own, with these events."""
    own = [(e.start, e.end) for e in events if e.busy]
    return [Busy(who=p, times=own) if p.casefold() == account.casefold() else Busy(who=p, unknown=True)
            for p in people]


def moment(text: str) -> datetime:
    """A moment as an API writes it, with any number of decimals; one without a zone is UTC."""
    found = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text))
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def whole_day(day: str, near: datetime) -> datetime:
    """The start of a day, in the time zone of `near`: a whole day has none of its own."""
    return datetime.combine(date.fromisoformat(day[:10]), time(), near.tzinfo or UTC)
