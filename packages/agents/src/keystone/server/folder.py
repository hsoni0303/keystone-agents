"""The person's folder over HTTP, theirs only: `GET /folder`, and `GET/PUT/DELETE /folder/{path}`. No route takes a
person's name."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse

from keystone.core.principal import Principal, public_thread, thread_key
from keystone.folder import Folder, FolderError, Kept
from keystone.server.capabilities import FOLDER, requires
from keystone.server.errors import body_within, refuse_with
from keystone.server.files import AS_A_FILE
from keystone.server.previews import preview as previewed

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(FOLDER))]


def shown(kept: Kept) -> dict[str, Any]:
    """A file as its person sees it. `by`: the agent that wrote it; null: the person."""
    return kept.model_dump(mode="json", exclude={"sha256", "thread"}) | {
        "thread_id": public_thread(kept.thread) if kept.thread else None}


def folder_routes(app: FastAPI, keystone: Keystone) -> None:
    """A `Folder` made for the Keystone before is used."""
    folder: Folder = keystone.service("folder", Folder)
    refuse_with(app, 422, FolderError)

    @app.get("/folder")
    async def listed(person: Person) -> dict[str, Any]:
        """The person's files: who wrote each and when, and what its figures are from."""
        files = await folder.list(person)
        return {"files": [shown(k) for k in files], "bytes": sum(k.size for k in files),
                "most_bytes": folder.config.max_total_bytes}

    @app.get("/folder/{path:path}", response_class=FileResponse)
    async def one(path: str, person: Person, preview: bool = False) -> Any:
        """The file itself; with `?preview=true` what is in it."""
        kept = await folder.get(person, path)
        if preview:
            return await previewed(folder.file(person, path), keystone.display, folder.config.read)
        return FileResponse(folder.file(person, path), filename=kept.path.rpartition("/")[2], headers=AS_A_FILE,
                            media_type="application/octet-stream")

    @app.put("/folder/{path:path}", status_code=201)
    async def put(path: str, request: Request, person: Person, shared: bool = False, thread: str | None = None
                  ) -> dict[str, Any]:
        """A file of the person's, its bytes as the request's body. It takes the place of one of that name. `shared`:
        agents may write on it too, as on a page that both work on; `thread`: the chat it belongs to."""
        data = await body_within(request, folder.config.max_bytes, "folder.refused", "a file")
        return shown(await folder.put(person, path, data, shared=shared,
                                      thread=thread_key(person, thread) if thread else None))

    @app.delete("/folder/{path:path}", status_code=204)
    async def delete(path: str, person: Person) -> None:
        await folder.delete(person, path)
