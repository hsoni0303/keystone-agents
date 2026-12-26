"""Files a person attaches to a chat. Two ways in, one store (`keystone.documents.Attachments`):

- `POST /threads/{thread_id}/attachments?name=report.pdf` with the file as the request's body
  (`fetch(url, {method: "POST", body: file})`, `curl --data-binary @report.pdf`);
- a `document` part in an AG-UI message, with the bytes in it. The part is kept as an attachment and the message goes
  on as text, so the bytes never reach the model or the chat's history.

A file the server would have to fetch itself (a part with a `url`) is refused: send the bytes."""

from __future__ import annotations

import base64
import binascii
import mimetypes
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

from ag_ui.core import RunAgentInput, UserMessage
from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse

from keystone.artifacts import Artifact
from keystone.core.display import Display
from keystone.core.principal import Principal, thread_key
from keystone.core.words import phrase
from keystone.documents import Attachment, AttachmentError, Attachments, DocumentError
from keystone.server.capabilities import FILES, require, requires
from keystone.server.chat_state import newest_question, resume_answers
from keystone.server.errors import body_within, refusal, refuse_with
from keystone.server.previews import as_shown
from keystone.server.previews import preview as previewed
from keystone.server.threads import Chat

if TYPE_CHECKING:
    from keystone.agents import Keystone

AS_A_FILE = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"}
"""A made file is shown as what it is and runs nothing, also when a browser opens it on the server's own address."""
OFFICE = "application/vnd.openxmlformats-officedocument."
ATTACHED = phrase("I attached {names}.")
MIME_ENDINGS = {f"{OFFICE}wordprocessingml.document": ".docx", f"{OFFICE}spreadsheetml.sheet": ".xlsx",
                f"{OFFICE}presentationml.presentation": ".pptx", "application/vnd.ms-excel": ".xls",
                "text/csv": ".csv", "text/markdown": ".md", "text/plain": ".txt", "application/pdf": ".pdf"}

Files = Annotated[Principal, Depends(requires(FILES))]


def attachment_routes(app: FastAPI, keystone: Keystone) -> None:
    store = keystone.attachments
    refuse_with(app, 422, AttachmentError, DocumentError)

    @app.get("/threads/{thread_id}/attachments")
    async def attached(thread_id: str, principal: Chat) -> list[Attachment]:
        return store.list(thread_key(principal, thread_id))

    @app.post("/threads/{thread_id}/attachments", status_code=201)
    async def attach(thread_id: str, name: str, request: Request, principal: Files) -> Attachment:
        await app.state.chats.refuse_deleted(principal, thread_id)
        data = await body_within(request, store.config.max_bytes, "files.refused", "a file")
        return await store.add(thread_key(principal, thread_id), name, data)

    @app.get("/threads/{thread_id}/attachments/{file_id}", response_class=FileResponse)
    async def download(thread_id: str, file_id: str, principal: Chat, preview: bool = False) -> Any:
        """The file; with `?preview=true` what was read in it."""
        if preview:
            return as_shown(store.document(thread_key(principal, thread_id), file_id), keystone.display)
        return sent_as_file(store, thread_key(principal, thread_id), file_id)

    @app.delete("/threads/{thread_id}/attachments/{file_id}")
    async def detach(thread_id: str, file_id: str, principal: Chat) -> Attachment:
        return store.remove(thread_key(principal, thread_id), file_id)


def sent_as_file(store: Attachments, key: str, file_id: str) -> FileResponse:
    """A person's own file back to them, as it came."""
    return FileResponse(store.original(key, file_id), filename=store.find(key, file_id).name,
                        media_type="application/octet-stream")


def artifact_routes(app: FastAPI, keystone: Keystone) -> None:
    """The files agents made in a chat."""
    store = keystone.artifacts.store

    @app.get("/threads/{thread_id}/artifacts")
    async def made(thread_id: str, principal: Chat) -> list[Artifact]:
        return store.list(thread_key(principal, thread_id))

    @app.get("/threads/{thread_id}/artifacts/{artifact_id}/files/{name}", response_class=FileResponse)
    async def artifact_file(thread_id: str, artifact_id: str, name: str, principal: Chat, preview: bool = False
                            ) -> Any:
        """The file; with `?preview=true` what is in it."""
        path = store.file(thread_key(principal, thread_id), artifact_id, name)
        if preview:
            return await previewed(path, keystone.display)
        return FileResponse(path, filename=name, headers=AS_A_FILE)

    @app.delete("/threads/{thread_id}/artifacts/{artifact_id}")
    async def remove_artifact(thread_id: str, artifact_id: str, principal: Chat) -> Artifact:
        return store.remove(thread_key(principal, thread_id), artifact_id)


def _parts(message: Any) -> list[Any]:
    """The parts of a person's message that are not text."""
    if not isinstance(message, UserMessage) or isinstance(message.content, str):
        return []
    return [p for p in message.content if p.type != "text"]


def _name(part: Any) -> str:
    """The file's name as the client gave it, with the ending its type has when the name has none."""
    about = part.metadata if isinstance(part.metadata, dict) else {}
    name = str(about.get("filename") or about.get("fileName") or about.get("name") or part.type)
    mime = (getattr(part.source, "mime_type", None) or "").split(";")[0].strip().lower()
    ending = "" if Path(name).suffix else MIME_ENDINGS.get(mime) or mimetypes.guess_extension(mime) or ""
    return name + ending


def _bytes(part: Any) -> bytes:
    if part.source.type != "data":
        raise AttachmentError(f"'{_name(part)}' was sent as an address, not as a file", fix="send the file's bytes")
    try:
        return base64.b64decode(part.source.value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AttachmentError(f"'{_name(part)}' did not arrive whole", fix="send it again, base64-encoded") from exc


def _as_text(message: Any, display: Display) -> Any:
    """The message as text; one that is only files says which."""
    if not isinstance(message, UserMessage) or isinstance(message.content, str):
        return message
    text = "\n".join(p.text for p in message.content if p.type == "text").strip()
    names = ", ".join(_name(p) for p in _parts(message))
    return message.model_copy(update={"content": text or display.say(ATTACHED, names=names)})


async def keep_sent_files(app: FastAPI, agent: str, principal: Principal, sent: RunAgentInput) -> RunAgentInput:
    """The run's input with every message as text, once the files in the person's new message are attached to the
    chat. Files in earlier messages were attached when those were new."""
    if not any(isinstance(m, UserMessage) and not isinstance(m.content, str) for m in sent.messages):
        return sent
    parts = [] if resume_answers(sent) else _parts(newest_question(sent))
    if parts:
        require(app, FILES, principal)
        keystone: Keystone = app.state.keystone
        try:
            if not keystone.reads_files(agent):
                raise AttachmentError(f"{keystone.label(agent)} can't read attached files")
            for part in parts:
                await keystone.attachments.add(thread_key(principal, sent.thread_id), _name(part), _bytes(part))
        except AttachmentError as exc:
            raise refusal(exc) from exc
    return sent.model_copy(update={"messages": [_as_text(m, app.state.keystone.display) for m in sent.messages]})
