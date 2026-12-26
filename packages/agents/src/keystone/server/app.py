"""The keystone server: each served agent speaks AG-UI over SSE, so any AG-UI client (CopilotKit, assistant-ui,
your own) can be its frontend. Routes:

- `GET /health`: the process is up; `GET /ready`: it takes questions and its model servers answer (503 otherwise);
- `GET /capabilities`: each feature for the caller, on or off, and why it is off;
- `GET /agents`: the agents served, with their labels and descriptions;
- `POST /agents/{name}`: run the agent on an AG-UI `RunAgentInput`, answered as an AG-UI event stream. The run
  goes on if the client leaves; each event has an SSE id;
- `GET /threads`: the person's chats, a page at a time, or with `?search=` those with these words;
  `GET/PATCH/DELETE /threads/{thread_id}`: one of them, its name, pinned, archived, and gone;
  `GET /threads/{thread_id}/messages`: what was said, and what waits for the person;
- `GET /threads/{thread_id}/runs/{run_id}/stream`: re-attach: the events after `Last-Event-ID` (or `?after=`),
  then live ones;
- `POST /threads/{thread_id}/runs/{run_id}/cancel`: stop a run;
- `POST /threads/{thread_id}/steer`: a message to a running question;
- `POST /threads/{thread_id}/answer-now`: stop the work of a running question and answer with what it holds;
- `GET/POST /threads/{thread_id}/attachments`, `GET/DELETE /threads/{thread_id}/attachments/{file_id}`: files the
  person attached to the chat (`keystone.server.files`);
- `GET /threads/{thread_id}/artifacts`, `GET .../artifacts/{id}/files/{name}`, `DELETE .../artifacts/{id}`: files
  agents made in the chat; an answer's `data.artifacts` names those that belong to it;
- `POST /threads/{thread_id}/artifacts/{id}/page`, `GET /pages/{address}`, `POST .../artifacts/{id}/data`: a small web
  app made in the chat, shown for a short time, and its data as of now (`keystone.server.pages`);
- `GET /requests`, `GET/PATCH /requests/{id}`, `POST /requests/{id}/send`, `withdraw`, `discard`, `approve`,
  `send-back`, `record`: requests agents drafted, sent by one person and approved by another
  (`keystone.server.requests`);
- `GET/PATCH/DELETE /memory`, `GET/POST/DELETE /memory/{kind}`, `PATCH/DELETE /memory/{kind}/{id}`,
  `POST /memory/{kind}/changes`, `.../changes/{id}/apply`, `.../undo`: what is remembered of the caller and their
  switches over it (`keystone.server.memory`); `forwardedProps.incognito` keeps a chat out of it;
- `GET /agents/specs`, `GET/PUT/DELETE /agents/specs/{name}`, `POST /agents/specs/check`, and `GET .../versions`,
  `GET .../compare`, `POST .../rollback` of one: agents changed while the server runs, by the roles
  `server.agent_editors` names (`keystone.server.specs`);
- `GET /improvements`, `GET /improvements/{id}`, `POST /improvements/{id}/keep`, `drop`: what was found to make agents
  better, for the same roles (`keystone.server.improvements`);
- `GET/DELETE /computer`, `POST /computer/hand`, `secret`, `view`, `GET /computer/screen`: the computer the caller's
  agents use, watched and taken over (`keystone.server.computer`);
- `GET/POST /standing`, `GET/PATCH/DELETE /standing/{id}`, `POST /standing/{id}/confirm`, `pause`, `resume`, `run`,
  `GET /standing/{id}/runs`, `GET /standing/news`, `POST /standing/news/seen`, `GET /standing/news/stream`: what runs by
  itself for the person, and what it told them (`keystone.server.standing`);
- `GET/POST /rules`, `GET /rules/actions`, `DELETE /rules/{id}`: what the person said once (`keystone.server.rules`);
- `GET /spending`, `GET /threads/{thread_id}/spending`: what the person's questions used (`keystone.server.spending`);
- `GET /did`: all that was done for the person (`keystone.server.did`);
- `POST /hooks/{id}`: another system wakes a standing agent (`keystone.server.standing`);
- `/own-agents`, `GET/PUT /threads/{thread_id}/own-agent`, `/team`: agents that the person made
  (`keystone.server.own_agents`);
- `GET/POST /channels`, `GET/PATCH/DELETE /channels/{id}`, `GET /channels/{id}/threads`,
  `PUT /threads/{thread_id}/channel`, `GET /threads/{thread_id}/opened`: where chats stand, and those agents opened
  (`keystone.server.channels`);
- `GET/POST /binders`, `GET/PATCH/DELETE /binders/{id}`, `GET /binders/{id}/threads`, `GET/POST /binders/{id}/files`,
  `GET/DELETE /binders/{id}/files/{file_id}`, `GET/PUT /threads/{thread_id}/binder`: what the person keeps together for
  some of their chats (`keystone.server.binders`);
- `GET/POST /notes`, `GET/PATCH/DELETE /notes/{id}`, `POST /threads/{thread_id}/messages/{message_id}/note`: the
  person's notes (`keystone.server.notes`);
- `GET/POST /skills`, `GET/PATCH/DELETE /skills/{id}`, `POST /threads/{thread_id}/skill`: how the person wants some work
  done, and one written down from a chat (`keystone.server.skills`);
- `GET/PATCH/DELETE /preferences`: what the person set for themselves (`keystone.server.preferences`);
- `GET /notices`, `POST /notices/seen`, `GET /notices/stream`: what happened while the person was away
  (`keystone.server.notices`);
- `GET/PATCH/DELETE /brief`, `POST /brief/sections/{name}`, `POST /brief/preview`: a short message each morning
  (`keystone.server.brief`);
- `GET/POST /threads/{thread_id}/shares`, `GET /shares`, `DELETE /shares/{id}`: links to a copy of a chat;
  `GET /shared`, `GET /shared/files/{file_id}`: what a link shows (`keystone.server.shares`);
- `GET/POST /todos`, `GET/PATCH/DELETE /todos/{id}`, `POST /todos/{id}/start`: the person's to-do list
  (`keystone.server.todos`);
- `GET /folder`, `GET/PUT/DELETE /folder/{path}`: the files all agents of the person share (`keystone.server.folder`);
- `GET/PUT/DELETE /threads/{thread_id}/answers/{answer_id}/feedback`, `POST .../problem`,
  `GET /threads/{thread_id}/feedback`, and for the roles that may read them `GET /review`, `GET /review/{code}`: what
  people think of their answers (`keystone.server.feedback`);
- `GET /speech`, `POST /speech/transcribe`, `GET /threads/{thread_id}/messages/{message_id}/speech`: a recording as
  text, and an answer read aloud (`keystone.server.speech`);
- `POST /calls`, the WebSocket `/calls/line`: a live call with the agents in one of the person's chats
  (`keystone.server.calls`);
- `GET /chat-apps`, `POST /chat-apps/{name}/code`, `DELETE /chat-apps/{name}`, `POST /chat-apps/{name}/updates`:
  accounts of chat apps linked to people, and what they write there (`keystone.server.chat_apps`);
- `GET /did`: what was done for the person, and why (`keystone.server.did`);
- `GET /waiting`: all that waits for the person; `POST /pause`, `POST /resume`: what works without them;
- `GET /connectors`, `GET/POST /connections`, `POST /connections/finish`, `DELETE /connections/{id}`, `GET /outbox`,
  `GET/PATCH /outbox/{id}`, `POST /outbox/{id}/send`, `discard`: the caller's own mailboxes and calendars, and the
  mails and events that wait for them to be sent (`keystone.server.connectors`);
- `GET/POST/DELETE /threads/{thread_id}/queue`, `PATCH/DELETE /threads/{thread_id}/queue/{item_id}`,
  `POST /threads/{thread_id}/queue/pause`: questions waiting for the thread's running question to end;
  `POST /threads/{thread_id}/queue/{item_id}/run`: start one now; `.../steer`: send it to the running question;
- `POST /threads/{thread_id}/unread/{id}/ask`, `DELETE /threads/{thread_id}/unread/{id}`: a message that reached a
  run too late, asked as a question or dropped;
- `GET /metrics`: the numbers for Prometheus, with `observability.metrics` (`keystone.server.observed`);
- agents served to other agents over A2A, each under its own path (`keystone.server.a2a`).

A refusal is `{"detail": {"code", "reason", "fix", ...}}`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from ag_ui.core import RunAgentInput
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from keystone.core.depth import DepthError, depth_named
from keystone.core.errors import require_extra
from keystone.core.plugins import import_object
from keystone.core.principal import thread_key
from keystone.server.activity import activity_routes
from keystone.server.assistant import assistant_routes
from keystone.server.auth import AuthProvider, Person, auth_provider
from keystone.server.binders import binder_routes
from keystone.server.brief import brief_routes
from keystone.server.calls import call_routes
from keystone.server.capabilities import Capability, capabilities
from keystone.server.channels import channel_routes
from keystone.server.chat_apps import chat_app_routes
from keystone.server.chat_state import depth_asked, handed_to, newest_question, still_waits
from keystone.server.chats import Chats, chat_routes
from keystone.server.computer import computer_routes
from keystone.server.config import ServerConfig, one_of, served_agents, server_config
from keystone.server.connectors import connector_routes
from keystone.server.did import did_routes
from keystone.server.errors import Refused, checked_text, no_model, refuse_alike, refuse_with
from keystone.server.feedback import feedback_routes
from keystone.server.files import artifact_routes, attachment_routes, keep_sent_files
from keystone.server.folder import folder_routes
from keystone.server.guard import Guard
from keystone.server.improvements import improvement_routes
from keystone.server.memory import memory_routes
from keystone.server.notes import note_routes
from keystone.server.notices import notice_routes
from keystone.server.observed import observed_app
from keystone.server.own_agents import own_agent_routes
from keystone.server.pace import Pace
from keystone.server.pages import page_routes
from keystone.server.pausing import pausing_routes
from keystone.server.preferences import preference_routes
from keystone.server.queue import Queues
from keystone.server.reaching import Reach
from keystone.server.requests import request_routes
from keystone.server.rules import rule_routes
from keystone.server.runs import RunRegistry
from keystone.server.searching import Search
from keystone.server.shares import share_routes
from keystone.server.skills import skill_routes
from keystone.server.specs import spec_routes
from keystone.server.speech import speech_routes
from keystone.server.spending import spending_routes
from keystone.server.standing import standing_routes
from keystone.server.starting import Starts
from keystone.server.threads import Chat, queue_routes, stream, thread_routes
from keystone.server.titles import Titles
from keystone.server.todos import todo_routes
from keystone.server.upkeep import Upkeep
from keystone.server.waiting import waiting_routes
from keystone.standing import LookBack
from keystone.storage import (
    ChatsHere,
    LastingChats,
    LastingPace,
    LastingQueues,
    Orders,
    PaceHere,
    RunRecords,
    StorageError,
)
from keystone.timetable import Timetable

if TYPE_CHECKING:
    from keystone.agents import Keystone


log = logging.getLogger("keystone.server")
ROOM_FOR_HISTORY = 4_000_000
"""Bytes of a request beside a file: clients send the chat's earlier messages along."""


def _workspace_routes(app: FastAPI, keystone: Keystone, chats: Chats, reach: Reach, starts: Starts) -> list[Any]:
    """What stands around a person's chats: channels, binders, notes, skills, shared ones, their settings, the to-do
    list, what they think of their answers, their mailboxes and calendars, what waits for them, what they are told,
    their brief, agents they made, and a pause for all of it. Returns those that have work of their own (`watch`)."""
    channel_routes(app, keystone, chats)
    binder_routes(app, keystone, chats)
    note_routes(app, keystone, chats)
    skill_routes(app, keystone, chats)
    preference_routes(app, keystone)
    todo_routes(app, keystone, chats)
    folder_routes(app, keystone)
    feedback_routes(app, keystone)
    connector_routes(app, keystone)
    waits = waiting_routes(app, keystone, chats)
    activity_routes(app, keystone, chats, waits)
    keystone.services["channels"].threads.waits = waits
    did_routes(app, keystone, chats)
    pausing_routes(app, keystone, chats, reach)
    timetable: Timetable = keystone.service("timetable", Timetable)
    timetable.again = starts.person
    if any(kind.outcome for kind in keystone.requests.kinds.values()):
        keystone.service("look_back", LookBack)
    chores = [share_routes(app, keystone, chats), notice_routes(app, keystone, chats), timetable]
    brief_routes(app, keystone, waits)
    own_agent_routes(app, keystone, chats, starts)
    return chores


def create_app(keystone: Keystone, config: ServerConfig | None = None, *, auth: AuthProvider | None = None) -> FastAPI:
    config = config or server_config(keystone)
    provider = auth or auth_provider(config)
    served = served_agents(keystone, config)
    records = RunRecords(keystone.storage, lost_after=config.take_over_seconds) if keystone.storage else None
    runs = RunRegistry(retain_seconds=config.keep_runs_seconds, keepalive_seconds=config.keepalive_seconds,
                       stop_seconds=config.stop_seconds, records=records,
                       most_at_once=config.limits.runs_at_once, kept_for_person=config.limits.kept_for_person)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await keystone.open()
        watching = [asyncio.create_task(one.watch()) for one in (
            app.state.upkeep, app.state.reach, app.state.clock, app.state.chat_apps, *chores)]
        yield
        await runs.stop()
        await app.state.chats.stop()
        for task in watching:
            task.cancel()
        await asyncio.gather(*watching, return_exceptions=True)
        await keystone.close()

    pages: dict[str, Any] = {} if config.docs else {"openapi_url": None}
    app = FastAPI(title="keystone", summary="Agents over AG-UI", lifespan=lifespan, **pages)
    app.add_middleware(Guard, max_bytes=config.max_request_bytes or keystone.attachments.config.max_bytes * 3 // 2
                       + ROOM_FOR_HISTORY)
    if config.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=config.cors_origins, allow_methods=["*"],
                           allow_headers=["*"], allow_credentials="*" not in config.cors_origins)
    chores = observed_app(app, keystone)
    refuse_alike(app)
    refuse_with(app, 422, DepthError)

    app.state.auth, app.state.runs = provider, runs
    app.state.pace = Pace(config.limits.requests_per_minute, LastingPace(records.storage) if records else PaceHere())
    app.state.keystone, app.state.config = keystone, config

    _info_routes(app, keystone, config, served)

    starts = Starts(keystone, runs, provider, interrupt_outcome=config.interrupt_outcome)
    queues = Queues(runs, starts.queued, most=config.max_queued, again=starts.person,
                    store=LastingQueues(records.storage) if records else None)
    reach = app.state.reach = Reach(keystone, runs, Orders(records.storage) if records else None)
    chats = Chats(keystone, runs, queues, reach, LastingChats(records.storage) if records else ChatsHere(),
                  None if config.title_model == "off" else Titles(keystone, config.title_model))
    starts.chats = app.state.chats = chats
    app.state.upkeep = Upkeep(runs, queues, starts.again, [*{*served, *_served_to_others(app, starts)}])

    _question_route(app, chats, starts, served)
    chat_routes(app, chats, Search(chats, keep=config.search_chats).find)
    assistant_routes(app, keystone, chats)
    thread_routes(app, reach, runs, queues, config)
    _kept_routes(app, keystone, config)
    app.state.clock = standing_routes(app, keystone, config, starts, reach)
    chores += _workspace_routes(app, keystone, chats, reach, starts)
    queue_routes(app, reach, queues, config, served)
    app.state.chat_apps, app.state.calls = chat_app_routes(app, starts, reach), call_routes(app, starts, reach)
    for own in config.routes:
        import_object(own)(app, keystone)
    return app


def _question_route(app: FastAPI, chats: Chats, starts: Starts, served: list[str]) -> None:
    keystone, runs, config = chats.keystone, chats.runs, app.state.config

    @app.post("/agents/{name}")
    async def run(name: str, input_data: RunAgentInput, request: Request, principal: Chat) -> StreamingResponse:
        one_of(served, name)
        if await keystone.model_down(name):
            raise no_model()
        await chats.refuse_deleted(principal, input_data.thread_id)
        input_data = await keep_sent_files(app, name, principal, input_data)
        depth_named(keystone.builder.depths, depth_asked(input_data))
        handed_to(keystone.agent(name), input_data)
        newest = newest_question(input_data)
        if newest is not None:
            checked_text(str(newest.content), config.max_question_chars)
        if await runs.running(thread_key(principal, input_data.thread_id)) is None and not await still_waits(
                keystone, name, principal, input_data):
            raise Refused(409, "question.answered", "nothing waits for this answer: it was given already")
        return stream(runs, await starts.asked(name, principal, input_data), request)


def _kept_routes(app: FastAPI, keystone: Keystone, config: ServerConfig) -> None:
    """What is kept beside the chats."""
    for routes in (attachment_routes, artifact_routes, page_routes, request_routes, rule_routes, spec_routes,
                   improvement_routes, computer_routes, speech_routes, spending_routes):
        routes(app, keystone)
    memory_routes(app, keystone, config)


def _served_to_others(app: FastAPI, starts: Starts) -> list[str]:
    """The agents of `a2a.serve`, now served to agents elsewhere (extra `a2a`)."""
    if not (starts.keystone.features.a2a and starts.keystone.a2a and starts.keystone.a2a.serve):
        return []
    require_extra("a2a", "a2a")
    from keystone.server.a2a import a2a_routes

    return [desk.agent for desk in a2a_routes(app, starts)]


async def _up_to_date(keystone: Keystone) -> None:
    """With the agents as they stand now; as they were last known when the database doesn't answer."""
    try:
        await keystone.refresh()
    except StorageError as exc:
        log.warning("whether agents were edited could not be read: %s", exc)


def _info_routes(app: FastAPI, keystone: Keystone, config: ServerConfig, served: list[str]) -> None:
    """What this server is and whether it can work now."""

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "agents": served}

    @app.get("/ready")
    async def ready() -> JSONResponse:
        down = [name for name in served if await keystone.model_down(name)]
        lost = keystone.storage is not None and not await keystone.storage.ping()
        status = "stopping" if app.state.runs.stopping else "storage_down" if lost else "model_down" if down else "ok"
        return JSONResponse({"status": status, "agents_down": down}, 200 if status == "ok" else 503)

    @app.get("/capabilities")
    async def features(principal: Person) -> list[Capability]:
        await _up_to_date(keystone)
        return capabilities(keystone, config, principal)

    @app.get("/agents")
    async def agents(_: Person) -> list[dict[str, Any]]:
        await _up_to_date(keystone)
        listed = []
        for name in served:
            spec = keystone.agent(name)
            listed.append({"name": name, "label": keystone.label(name), "description": spec.description,
                           "kind": spec.kind, "path": f"/agents/{name}", "role": spec.role,
                           "can_call": app.state.calls.may_call(name)})
        return listed
