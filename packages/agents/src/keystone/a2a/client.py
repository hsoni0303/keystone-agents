"""An agent elsewhere, called over A2A: its card, a request sent, its work followed until it ends or asks something,
an answer given, a stop.

A request is sent once. When the connection is lost afterwards the task is picked up by its id, read or streamed again,
until its server has been silent for `GONE_S`."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Sequence
from contextlib import aclosing, asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
from a2a.client import A2ACardResolver, A2AClientError, Client, ClientCallContext, ClientConfig, ClientFactory
from a2a.helpers.proto_helpers import get_text_parts, new_text_message
from a2a.types.a2a_pb2 import (
    AgentCard,
    Artifact,
    CancelTaskRequest,
    GetTaskRequest,
    Message,
    Part,
    Role,
    SendMessageConfiguration,
    SendMessageRequest,
    StreamResponse,
    SubscribeToTaskRequest,
    TaskState,
    TaskStatus,
)
from a2a.utils.errors import A2AError, UnsupportedOperationError
from google.protobuf.json_format import MessageToDict

from keystone.a2a.config import JSON, MARKDOWN, TEXT, WELL_KNOWN
from keystone.a2a.progress import APPROVAL, QUESTION
from keystone.core.errors import KeystoneError
from keystone.core.http import bearer, is_transient, origin, read_within, trace_headers
from keystone.core.http import client as http_client
from keystone.core.plugins import import_object
from keystone.core.principal import Principal
from keystone.core.specparts import A2ABinding

GONE_S = 60.0
"""A server that answers nothing for so long is gone."""
QUIET_S = 60.0
"""A connection on which nothing comes for so long is made anew: servers send a sign of life more often."""
POLL_S = 1.0
"""Between two looks at a task whose server doesn't tell by itself."""
CARD_S = 10.0
"""How long a server may take to be reached, and to hand over its card."""
BINDINGS = ["JSONRPC", "HTTP+JSON"]
Standing = Literal["working", "waiting", "done", "failed", "cancelled"]
STANDS: dict[int, Standing] = {
    TaskState.TASK_STATE_COMPLETED: "done", TaskState.TASK_STATE_FAILED: "failed",
    TaskState.TASK_STATE_REJECTED: "failed", TaskState.TASK_STATE_CANCELED: "cancelled",
    TaskState.TASK_STATE_INPUT_REQUIRED: "waiting", TaskState.TASK_STATE_AUTH_REQUIRED: "failed"}


class RemoteError(KeystoneError):
    code = "a2a.remote"


@dataclass(frozen=True)
class Update:
    """What an agent elsewhere told last: where its task stands, in words, and what it has answered so far. Every word
    of it is outside content."""

    state: Standing
    text: str = ""
    task_id: str = ""
    context_id: str = ""
    asks: dict[str, Any] | None = None
    """What it waits for: {kind: question | approval, question, options}."""
    parts: list[Part] = field(default_factory=list)
    """Its answer: texts, data and files (A2A's own parts)."""

    @property
    def over(self) -> bool:
        return self.state != "working"

    @property
    def answer(self) -> str:
        return "\n\n".join(get_text_parts(self.parts)).strip()

    @property
    def data(self) -> list[Any]:
        return [MessageToDict(part.data) for part in self.parts if part.HasField("data")]


class RemoteAgent:
    """`RemoteAgent("https://museum.example.com/a2a", auth="service:<secret>")`, or a member's `a2a:` settings."""

    def __init__(self, where: str | A2ABinding, **binding: Any) -> None:
        self.binding = where if isinstance(where, A2ABinding) else A2ABinding.model_validate({"url": where, **binding})
        self._card: AgentCard | None = None
        self.rests_until = 0.0
        """Its card is not asked for on the side before then: its server was down."""

    @property
    def host(self) -> str:
        return httpx.URL(self.binding.url).host

    @property
    def known(self) -> bool:
        """Its card was read."""
        return self._card is not None

    async def card(self, *, timeout: float = CARD_S) -> AgentCard:
        """What it says of itself, read once. Only addresses where the project says the agent is are kept: a card can't
        have a secret or a person's token sent anywhere else."""
        if self._card is None:
            url = self.binding.card or self.binding.url.rstrip("/") + WELL_KNOWN
            base, _, path = url.partition("://")[2].partition("/")
            async with self._http() as http:
                with self._explained():
                    async with asyncio.timeout(timeout):
                        card = await A2ACardResolver(http, f"{url.partition('://')[0]}://{base}", path or "/"
                                                 ).get_agent_card(http_kwargs={"headers": self._headers(None)})
            here = origin(self.binding.url)
            kept = [i for i in card.supported_interfaces if origin(i.url) == here]
            if not kept:
                raise RemoteError(f"the card of {self.host} names no address there", fix="set a2a.url to the address "
                                  "the agent is served at, or have its card name this one")
            del card.supported_interfaces[:]
            card.supported_interfaces.extend(kept)
            self._card = card
        return self._card

    async def ask(self, text: str, *, person: Principal | None = None, task_id: str = "", context_id: str = ""
                  ) -> Update:
        """Send a request, or with `task_id` the answer to what it asked, and wait until it ends or asks something."""
        last = Update("working")
        async with asyncio.timeout(self.binding.timeout), aclosing(self.stream(
                text, person=person, task_id=task_id, context_id=context_id)) as told:
            async for update in told:
                last = update
        return last

    async def stream(self, text: str | None, *, person: Principal | None = None, task_id: str = "",
                     context_id: str = "", after: Sequence[str] = ()) -> AsyncGenerator[Update]:
        """The same as it goes. Without a text, a task that was begun earlier is followed. `after`: ended tasks of this
        context that the request builds on; an ended task itself can't be gone on with."""
        async with self._client(person) as (client, call, streams):
            reading = _Reading(task_id, context_id)
            if text is not None:
                message = new_text_message(text, context_id=context_id or None, task_id=task_id or None,
                                           role=Role.ROLE_USER)
                message.message_id = uuid.uuid4().hex
                message.reference_task_ids.extend(after)
                asked = SendMessageRequest(message=message, configuration=SendMessageConfiguration(
                    accepted_output_modes=[TEXT, MARKDOWN, JSON]))
                with self._explained():
                    async for update in self._until_lost(client.send_message(asked, context=call), reading):
                        yield update
            async for update in self._picked_up(client, call, reading, streams):
                yield update

    async def _until_lost(self, stream: AsyncIterator[StreamResponse], reading: _Reading) -> AsyncIterator[Update]:
        try:
            async with aclosing(stream) as told:  # type: ignore[type-var]
                async for response in told:
                    yield reading.take(response)
        except UnsupportedOperationError:
            raise
        except A2AError as exc:
            if not reading.task_id or not _passing(exc):
                raise self._said(exc) from exc

    async def _picked_up(self, client: Client, call: ClientCallContext, reading: _Reading, streams: bool
                         ) -> AsyncIterator[Update]:
        """The task by its id for as long as it works and its server is there."""
        heard = time.monotonic()
        while not reading.now.over:
            if not reading.task_id:
                raise RemoteError(f"{self.host} ended without an answer")
            try:
                yield reading.take(StreamResponse(task=await client.get_task(GetTaskRequest(id=reading.task_id),
                                                                             context=call)))
                heard = time.monotonic()
            except A2AError as exc:
                if not _passing(exc):
                    raise self._said(exc) from exc
                if time.monotonic() - heard > GONE_S:
                    raise RemoteError(f"{self.host} has gone: it answered nothing for {GONE_S:.0f} seconds") from exc
            if streams and not reading.now.over and time.monotonic() - heard < POLL_S:
                with suppress(UnsupportedOperationError):  # it ended just now, or can only be read
                    async for update in self._until_lost(client.subscribe(
                            SubscribeToTaskRequest(id=reading.task_id), context=call), reading):
                        heard = time.monotonic()
                        yield update
            if not reading.now.over:
                await asyncio.sleep(POLL_S)

    async def tell(self, text: str, task_id: str, *, person: Principal | None = None) -> None:
        """Send a task that works a message, without waiting for what it does with it."""
        message = new_text_message(text, task_id=task_id, role=Role.ROLE_USER)
        async with self._client(person, streaming=False) as (client, call, _):
            with self._explained():
                async for _told in client.send_message(SendMessageRequest(message=message), context=call):
                    return

    async def cancel(self, task_id: str, *, person: Principal | None = None) -> None:
        async with self._client(person) as (client, call, _):
            with self._explained():
                await client.cancel_task(CancelTaskRequest(id=task_id), context=call)

    async def fetch(self, part: Part, most: int, *, person: Principal | None = None) -> bytes:
        """A file it answered with: its bytes, or what is at its address when that is on the agent's own server."""
        if part.HasField("raw"):
            data: bytes | None = part.raw if len(part.raw) <= most else None
        else:
            if origin(part.url) != origin(self.binding.url):
                raise RemoteError(f"{self.host} named a file on another server")
            try:
                async with (self._http() as http,
                            http.stream("GET", part.url, headers=self._headers(person)) as response):
                    response.raise_for_status()
                    data = await read_within(response, most)
            except httpx.HTTPError as exc:
                raise RemoteError(f"{self.host} did not hand over its file") from exc
        if data is None:
            raise RemoteError(f"a file of {self.host} is larger than the {most:,} bytes taken here")
        return data

    @asynccontextmanager
    async def _client(self, person: Principal | None, *, streaming: bool = True
                      ) -> AsyncIterator[tuple[Client, ClientCallContext, bool]]:
        card = await self.card()
        streams = streaming and self.binding.stream and card.capabilities.streaming
        async with self._http() as http:
            try:
                client = ClientFactory(ClientConfig(httpx_client=http, streaming=streams, polling=not streams,
                                                    supported_protocol_bindings=BINDINGS)).create(card)
            except ValueError as exc:
                raise RemoteError(f"{self.host} speaks no A2A that is spoken here", fix="its card must name a "
                                  "JSONRPC or HTTP+JSON interface of version 1.0 or 0.3") from exc
            yield client, ClientCallContext(service_parameters=self._headers(person)), streams

    @asynccontextmanager
    async def _http(self) -> AsyncIterator[httpx.AsyncClient]:
        """An HTTP client of its own, which is led nowhere else; the project's, when it brings one."""
        given = self.binding.http
        given = import_object(given) if isinstance(given, str) else given
        if isinstance(given, httpx.AsyncClient):
            yield given
            return
        limits = httpx.Timeout(CARD_S, read=QUIET_S)
        made: Callable[[], httpx.AsyncClient] = given or (lambda: http_client(follow=False))
        async with made() as http:
            http.timeout = limits
            yield http

    def _headers(self, person: Principal | None) -> dict[str, str]:
        """What goes with a request: the project's own headers, and who asks. Without `person` only the project."""
        headers = {name: value.get_secret_value() for name, value in self.binding.headers.items()}
        if self.binding.auth == "service" and self.binding.key is not None:
            headers |= bearer(self.binding.key)
        if self.binding.auth == "principal" and person is not None:
            if person.token is None:
                raise RemoteError(f"{self.host} is asked as the person, and this person came without a token",
                                  fix="sign in, or use auth: service:<secret>")
            headers |= person.bearer()
        traces = self.binding.auth == "principal" if self.binding.trace is None else self.binding.trace
        return headers | (trace_headers() if traces else {})

    @contextmanager
    def _explained(self) -> Iterator[None]:
        try:
            yield
        except A2AError as exc:
            raise self._said(exc) from exc
        except TimeoutError as exc:
            raise RemoteError(f"{self.host} did not answer in time") from exc

    def _said(self, exc: A2AError) -> RemoteError:
        """What went wrong, for the agent that asked. The other side's own words are outside content."""
        cause = exc.__cause__
        if isinstance(cause, httpx.HTTPStatusError):
            status = cause.response.status_code
            return RemoteError(f"{self.host} refused the request ({status})", fix="check a2a.auth and a2a.headers: "
                               "it doesn't accept who asks" if status in (401, 403) else None)
        if isinstance(cause, httpx.HTTPError) or isinstance(exc, A2AClientError):
            return RemoteError(f"{self.host} can't be reached" if _passing(exc) else
                               f"{self.host} answered what is no A2A")
        return RemoteError(f"{self.host} refused: {type(exc).__name__.removesuffix('Error')}")


@dataclass
class _Reading:
    """A task put together from what its stream says."""

    task_id: str = ""
    context_id: str = ""
    now: Update = field(default_factory=lambda: Update("working"))
    made: dict[str, Artifact] = field(default_factory=dict)

    def take(self, response: StreamResponse) -> Update:
        kind = response.WhichOneof("payload")
        if kind == "message":  # an answer without a task
            self.now = self._update("done", response.message, list(response.message.parts))
            return self.now
        about = getattr(response, kind)
        self.context_id = about.context_id or self.context_id
        if kind == "task":
            self.task_id = about.id
            self.made = {artifact.artifact_id: artifact for artifact in about.artifacts}
            return self._stands(about.status)
        self.task_id = about.task_id or self.task_id
        if kind == "status_update":
            return self._stands(about.status)
        artifact, known = about.artifact, self.made.get(about.artifact.artifact_id)
        if about.append and known is not None:
            known.parts.extend(artifact.parts)
        else:
            self.made[artifact.artifact_id] = artifact
        self.now = self._update(self.now.state, None)
        return self.now

    def _stands(self, status: TaskStatus) -> Update:
        self.now = self._update(STANDS.get(status.state, "working"), status.message)
        return self.now

    def _update(self, state: Standing, message: Message | None, parts: list[Part] | None = None) -> Update:
        said = "\n".join(get_text_parts(message.parts)).strip() if message is not None else ""
        about = [MessageToDict(p.data) for p in message.parts if p.HasField("data")] if message is not None else []
        asks = next((a for a in about if isinstance(a, dict) and a.get("kind") in (QUESTION, APPROVAL)), None)
        if state == "waiting" and asks is None:
            asks = {"kind": QUESTION, "question": said}
        parts = parts if parts is not None else [p for artifact in self.made.values() for p in artifact.parts]
        if state == "done" and not parts and message is not None:  # some say their answer with the end
            parts = list(message.parts)
        return Update(state, said, self.task_id, self.context_id, asks, parts)


def _passing(exc: BaseException) -> bool:
    """Whether a failure may be over a moment later."""
    return isinstance(exc.__cause__, httpx.HTTPError) and is_transient(exc.__cause__)
