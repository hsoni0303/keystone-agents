"""Small web apps made in a chat, over HTTP. An app is code that a model wrote, so it is shown as something that belongs
to nobody (`keystone.artifacts.pages`), and a frame can't send who is asking. So the client asks for the page's address,
as the person, with `POST /threads/{thread_id}/artifacts/{id}/page`; it is signed, opens that one page of that one
person, and only for a short time. `GET /pages/{address}` shows it.

`POST /threads/{thread_id}/artifacts/{id}/data` reads the app's data again, as the person and without a model. Its
answer is the message to hand to the frame, which has no way to the server itself:
`frame.contentWindow.postMessage(answer, "*")`."""

from __future__ import annotations

import base64
import hmac
import json
import secrets
import time
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from keystone.artifacts import Artifact, Material
from keystone.artifacts.apps import AppKind, AppSpec, held, sources_of
from keystone.artifacts.page_data import Given, data_of
from keystone.artifacts.pages import NOTHING_OUT, policy
from keystone.core.errors import KeystoneError, NotFoundError
from keystone.core.principal import Principal, thread_key
from keystone.core.references import BRACED
from keystone.core.results import utcnow
from keystone.server.config import PagesConfig
from keystone.server.errors import Refused
from keystone.server.threads import Chat
from keystone.standing.reading import nobody_there
from keystone.standing.recipes import read_again, recipe_of, team_tools
from keystone.standing.running import held_in
from keystone.storage import Chat as StoredChat

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.server.chats import Chats

NO_LONGER = "this address does not open a page, or not any more"


class Address(BaseModel):
    url: str
    expires_at: float
    """Seconds since 1970."""


class Addresses:
    """Signed names of pages: the chat, the artifact and until when."""

    def __init__(self, config: PagesConfig) -> None:
        self.config = config
        self._key = config.key.get_secret_value().encode() if config.key else secrets.token_bytes(32)

    def made(self, thread: str, artifact: str) -> Address:
        ends = time.time() + self.config.seconds
        said = _text(json.dumps([thread, artifact, ends]).encode())
        return Address(url=f"{self.config.url or ''}/pages/{said}.{self._signed(said)}", expires_at=ends)

    def read(self, address: str) -> tuple[str, str]:
        """The chat and the artifact. The signature is looked at before anything in it is."""
        said, _, signature = address.partition(".")
        if hmac.compare_digest(self._signed(said).encode(), signature.encode()):
            thread, artifact, ends = json.loads(base64.urlsafe_b64decode(said + "=" * (-len(said) % 4)))
            if time.time() < ends:
                return thread, artifact
        raise NotFoundError(NO_LONGER)

    def _signed(self, said: str) -> str:
        return _text(hmac.digest(self._key, f"keystone page {said}".encode(), "sha256"))


def _text(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def walls(framed_by: list[str]) -> dict[str, str]:
    """What a page is sent with. It says again what the file says of itself, and what only a server can say: that its
    origin is nobody's also in a tab of its own, who may frame it, and, to browsers that know it (Chrome from 152 on),
    that it connects to nothing at all, not even to look up a name."""
    return {
        "Content-Security-Policy": policy({
            "sandbox": "allow-scripts", **NOTHING_OUT, "script-src": "'unsafe-inline'",
            "frame-ancestors": " ".join(framed_by) or "'none'"}),
        "Connection-Allowlist": "()",
        "X-DNS-Prefetch-Control": "off",
        "Permissions-Policy": ", ".join(f"{what}=()" for what in (
            "camera", "microphone", "geolocation", "display-capture", "clipboard-read", "clipboard-write", "payment",
            "usb", "serial", "bluetooth", "hid", "midi", "fullscreen", "publickey-credentials-get")),
    }


def page_routes(app: FastAPI, keystone: Keystone) -> None:
    store, config = keystone.artifacts.store, app.state.config
    addresses = Addresses(config.pages)
    named = config.pages.framed_by
    framed_by = ["'self'", *config.cors_origins] if named is None else named
    host = (config.pages.url or "").partition("://")[2]

    def app_of(thread: str, artifact: str) -> Artifact:
        found = store.find(thread, artifact)
        if not isinstance(keystone.artifacts.kinds.get(found.kind), AppKind):
            raise Refused(409, "page.not_an_app", f"{artifact} is no small web app", fix="fetch its files")
        return found

    @app.post("/threads/{thread_id}/artifacts/{artifact_id}/page")
    async def address(thread_id: str, artifact_id: str, principal: Chat) -> Address:
        """Where the app can be seen for a short time, by whoever is given the address: for a frame, or a tab."""
        thread = thread_key(principal, thread_id)
        return addresses.made(thread, app_of(thread, artifact_id).id)

    @app.get("/pages/{address}")
    async def page(address: str, request: Request) -> FileResponse:
        if host and request.headers.get("host") != host:
            raise NotFoundError(NO_LONGER)
        thread, artifact = addresses.read(address)
        found = app_of(thread, artifact)
        return FileResponse(store.file(thread, artifact, found.files[0].name), media_type="text/html; charset=utf-8",
                            headers=walls(framed_by))

    @app.post("/threads/{thread_id}/artifacts/{artifact_id}/data")
    async def data(thread_id: str, artifact_id: str, principal: Chat) -> dict[str, Any]:
        chats: Chats = app.state.chats
        chat = await chats.one(principal, thread_id)
        app_of(chat.thread, artifact_id)
        try:
            return await read_anew(keystone, principal, chat, artifact_id)
        except KeystoneError as exc:
            raise Refused(409, "page.not_read", exc.message, fix="ask for a new version of it in the chat") from exc


async def read_anew(keystone: Keystone, person: Principal, chat: StoredChat, artifact: str) -> dict[str, Any]:
    """The app's data as of now. Each list and figure is read as it was when the app was made: with the same calls of
    the agent's tools, and what the person may not read any more is refused as it would be there."""
    ctx, _ = await held_in(keystone, chat.agent, person, chat.thread)
    made = next((r for r in ctx.results.all("artifact") if r.args.get("artifact") == artifact), None)
    if made is None:
        raise NotFoundError("the chat does not hold any more how this app was made")
    spec = AppSpec.model_validate(keystone.artifacts.spec_of(ctx, made))
    tools, labels = team_tools(keystone.builder, chat.agent), keystone.pack.labels if keystone.pack else None
    data: dict[str, Any] = {}
    sources = [caveat for caveat in spec.caveats if not BRACED.search(caveat)]  # a figure in one is of that day
    for one in spec.data:
        now = nobody_there(keystone, person, utcnow())
        found = await read_again(recipe_of(one.source, ctx, tools), now, tools)
        material = Material(now.results, now.display, labels)
        again = one.model_copy(update={"source": found.ref})
        part = data_of(material, [Given(one.name, held(again, material))])
        data = {name: data.get(name, {}) | value for name, value in part.items()}
        sources += sources_of(material, [found.ref], [])
    return {"keystone": "data", "data": data, "sources": list(dict.fromkeys(sources))}
