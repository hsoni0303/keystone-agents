"""Files an agent made, for the caller: small ones in the answer itself, larger ones at an address of this server that
wants the same key and token as every request."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from a2a.helpers.proto_helpers import new_raw_part, new_url_part
from a2a.types.a2a_pb2 import Part
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import Route

from keystone.a2a.records import TaskRecord
from keystone.core.errors import KeystoneError
from keystone.server.a2a.who import call_of
from keystone.server.errors import Refused, say_no
from keystone.server.files import AS_A_FILE

if TYPE_CHECKING:
    from keystone.server.a2a.desk import Desk


def file_parts(desk: Desk, task: TaskRecord, thread: str, made: dict[str, Any]) -> list[Part]:
    """The files of one artifact. One the person removed meanwhile is left out."""
    store, parts = desk.keystone.artifacts.store, []
    for file in made.get("files") or []:
        name, media_type = str(file["name"]), str(file["media_type"])
        try:
            path = store.file(thread, str(made["id"]), name)
            if file["size"] <= desk.config.inline_file_bytes:
                parts.append(new_raw_part(path.read_bytes(), media_type, name))
                continue
        except (KeystoneError, OSError):
            continue
        parts.append(new_url_part(f"{task.base}/files/{quote(task.context_id)}/{made['id']}/{quote(name)}", media_type,
                                  name))
    return parts


def file_route(desk: Desk) -> Route:
    async def file(request: Request) -> Response:
        about, asker = request.path_params, call_of(request).asker
        try:
            path = desk.keystone.artifacts.store.file(asker.thread(about["context_id"]), about["artifact_id"],
                                                      about["name"])
        except (KeystoneError, OSError):
            return await say_no(request, Refused(404, "not_found", "no such file"))
        return FileResponse(path, filename=about["name"], headers=AS_A_FILE)

    return Route("/files/{context_id}/{artifact_id}/{name}", file)
