"""A2A's request handler (the SDK's interface) over a served agent's tasks: the SDK reads and writes the protocol, over
JSON-RPC and REST, in 1.0 and 0.3."""

from __future__ import annotations

import functools
import inspect
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import aclosing, contextmanager
from typing import TYPE_CHECKING, Any

from a2a.server.context import ServerCallContext
from a2a.server.request_handlers.request_handler import RequestHandler, validate_request_params
from a2a.server.routes.common import DefaultServerCallContextBuilder
from a2a.types.a2a_pb2 import (
    CancelTaskRequest,
    DeleteTaskPushNotificationConfigRequest,
    GetExtendedAgentCardRequest,
    GetTaskPushNotificationConfigRequest,
    GetTaskRequest,
    ListTaskPushNotificationConfigsRequest,
    ListTaskPushNotificationConfigsResponse,
    ListTasksRequest,
    ListTasksResponse,
    SendMessageRequest,
    SubscribeToTaskRequest,
    Task,
    TaskPushNotificationConfig,
    TaskState,
)
from a2a.utils.errors import (
    A2AError,
    ExtendedAgentCardNotConfiguredError,
    InternalError,
    InvalidParamsError,
    UnsupportedOperationError,
)
from a2a.utils.task import (
    ListTasksCursor,
    decode_list_tasks_cursor,
    encode_list_tasks_cursor,
    validate_page_size,
)
from fastapi import HTTPException
from google.protobuf.json_format import MessageToDict, ParseDict
from starlette.requests import Request

from keystone.a2a.progress import OVER, WAITING, Told
from keystone.a2a.records import TaskRecord
from keystone.core.errors import NotFoundError, told
from keystone.server.a2a.desk import MOST_PUSHES, Desk
from keystone.server.a2a.who import Call, call_of
from keystone.server.run import log

if TYPE_CHECKING:
    from keystone.a2a.progress import TaskView

PAGE = 50


class Context(DefaultServerCallContextBuilder):
    """The SDK's context of a call, with who asks (`keystone.server.a2a.who`)."""

    def build(self, request: Request) -> ServerCallContext:
        context: ServerCallContext = super().build(request)
        context.state["call"] = call_of(request)
        return context


@contextmanager
def _said() -> Iterator[None]:
    """What went wrong, as the caller is told it: nothing of the machines behind."""
    try:
        yield
    except A2AError:
        raise
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"reason": str(exc.detail)}
        kind = InternalError if exc.status_code >= 500 else UnsupportedOperationError if \
            exc.status_code in (403, 409) else InvalidParamsError
        more = {k: v for k, v in detail.items() if k != "reason" and v is not None}
        raise kind(str(detail.get("reason")), more) from exc
    except NotFoundError as exc:
        raise InvalidParamsError(exc.message) from exc
    except Exception as exc:
        log.error("an A2A request failed", exc_info=exc)
        raise InternalError(told(exc)[1]) from exc


def _answered(method: Callable[..., Any]) -> Any:
    """The SDK's own checks of a request, the call in place of its context, and `_said` around the answer."""
    if inspect.isasyncgenfunction(method):
        @functools.wraps(method)
        async def stream(self: Any, params: Any, context: ServerCallContext) -> AsyncIterator[Any]:
            with _said():
                async with aclosing(method(self, params, context.state["call"])) as told_of:
                    async for item in told_of:
                        yield item

        return validate_request_params(stream)

    @functools.wraps(method)
    async def once(self: Any, params: Any, context: ServerCallContext) -> Any:
        with _said():
            return await method(self, params, context.state["call"])

    return validate_request_params(once)


class Handler(RequestHandler):
    def __init__(self, desk: Desk) -> None:
        self.desk = desk
        self.tasks = desk.tasks

    @_answered
    async def on_message_send(self, params: SendMessageRequest, call: Call) -> Task:
        task, view = await self.tasks.send(call, params)
        if not params.configuration.return_immediately:
            async for _ in self.tasks.follow(call.asker, task, view):
                pass
        return view.task()

    @_answered
    async def on_message_send_stream(self, params: SendMessageRequest, call: Call) -> AsyncIterator[Task | Told]:
        task, view = await self.tasks.send(call, params)
        async for item in self._stream(call, task, view):
            yield item

    @_answered
    async def on_subscribe_to_task(self, params: SubscribeToTaskRequest, call: Call) -> AsyncIterator[Task | Told]:
        task = await self.tasks.found(call.asker, params.id)
        view = await self.tasks.view(call.asker, task)
        if view.state in OVER:
            raise UnsupportedOperationError("the task is over: read it")
        async for item in self._stream(call, task, view):
            yield item

    async def _stream(self, call: Call, task: TaskRecord, view: TaskView) -> AsyncIterator[Task | Told]:
        """The task as it stands, then what happens in it until it ends or waits."""
        yield view.task()
        if view.state not in OVER | {WAITING}:
            async for update in self.tasks.follow(call.asker, task, view):
                yield update

    @_answered
    async def on_get_task(self, params: GetTaskRequest, call: Call) -> Task:
        return (await self.tasks.view(call.asker, await self.tasks.found(call.asker, params.id))).task()

    @_answered
    async def on_cancel_task(self, params: CancelTaskRequest, call: Call) -> Task:
        return (await self.tasks.cancel(call, await self.tasks.found(call.asker, params.id))).task()

    @_answered
    async def on_list_tasks(self, params: ListTasksRequest, call: Call) -> ListTasksResponse:
        """The asker's tasks, the one that changed last first. Only those shown are read, unless a state is asked
        for."""
        size = params.page_size if params.HasField("page_size") else PAGE
        validate_page_size(size)
        cursor = decode_list_tasks_cursor(params.page_token) if params.page_token else None
        if params.page_token and cursor is None:
            raise InvalidParamsError("no such page")
        since = params.status_timestamp_after.ToNanoseconds() if params.HasField("status_timestamp_after") else 0
        tasks = [t for t in await self.desk.records.all(call.asker, params.context_id or None) if t.updated >= since]
        if params.status != TaskState.TASK_STATE_UNSPECIFIED:
            tasks = [t for t in tasks if (await self.tasks.view(call.asker, t)).state == params.status]
        left = [t for t in tasks if cursor is None or (t.updated, t.id) < (cursor.timestamp_ns or 0, cursor.task_id)]
        page = ListTasksResponse(page_size=size, total_size=len(tasks))
        for one in left[:size]:
            shown = (await self.tasks.view(call.asker, one)).task()
            if not params.include_artifacts:
                shown.ClearField("artifacts")
            page.tasks.append(shown)
        if len(left) > size:
            last = left[size - 1]
            page.next_page_token = encode_list_tasks_cursor(ListTasksCursor(last.updated, last.id))
        return page

    @_answered
    async def on_create_task_push_notification_config(self, params: TaskPushNotificationConfig, call: Call
                                                      ) -> TaskPushNotificationConfig:
        task = await self.tasks.found(call.asker, params.task_id)
        config = self.desk.push_config(call.asker, MessageToDict(params, preserving_proto_field_name=True))
        others = [c for c in task.push if c["id"] != config["id"]]
        if len(others) >= MOST_PUSHES:
            raise UnsupportedOperationError(f"a task tells at most {MOST_PUSHES} addresses of its end")
        task.push = [*others, config]
        await self.desk.records.put(call.asker, task)
        return _push(task, config)

    @_answered
    async def on_get_task_push_notification_config(self, params: GetTaskPushNotificationConfigRequest, call: Call
                                                   ) -> TaskPushNotificationConfig:
        task = await self.tasks.found(call.asker, params.task_id)
        found = next((c for c in task.push if c["id"] == params.id), None)
        if found is None:
            raise InvalidParamsError("the task has no such address")
        return _push(task, found)

    @_answered
    async def on_list_task_push_notification_configs(self, params: ListTaskPushNotificationConfigsRequest, call: Call
                                                     ) -> ListTaskPushNotificationConfigsResponse:
        task = await self.tasks.found(call.asker, params.task_id)
        return ListTaskPushNotificationConfigsResponse(configs=[_push(task, c) for c in task.push])

    @_answered
    async def on_delete_task_push_notification_config(self, params: DeleteTaskPushNotificationConfigRequest, call: Call
                                                      ) -> None:
        task = await self.tasks.found(call.asker, params.task_id)
        task.push = [c for c in task.push if c["id"] != params.id]
        await self.desk.records.put(call.asker, task)

    @_answered
    async def on_get_extended_agent_card(self, params: GetExtendedAgentCardRequest, call: Call) -> Any:
        raise ExtendedAgentCardNotConfiguredError


def _push(task: TaskRecord, config: dict[str, Any]) -> TaskPushNotificationConfig:
    found: TaskPushNotificationConfig = ParseDict({**config, "task_id": task.id}, TaskPushNotificationConfig())
    return found
