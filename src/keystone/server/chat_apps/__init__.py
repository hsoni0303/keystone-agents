"""Chat apps over HTTP. For the person, where they are signed in:

- `GET /chat-apps`: the apps there are, each with the account linked to the caller;
- `POST /chat-apps/{name}/code`: a code to send to the bot, until when it holds, and an address that does so;
- `DELETE /chat-apps/{name}`: end the link.

For the app: `POST /chat-apps/{name}/updates` takes its messages, where it has a `webhook`. It says who it is with a
secret of its own."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request

from keystone.chat_apps import ChatAppError, ChatApps, ChatAppUnavailableError
from keystone.core.chat_apps import Link
from keystone.core.principal import Principal
from keystone.server.capabilities import CHAT_APPS, requires
from keystone.server.chat_apps.reading import Reading
from keystone.server.chat_apps.talk import Talk
from keystone.server.errors import refuse_with
from keystone.server.reaching import Reach
from keystone.server.run import log
from keystone.server.starting import Starts

Person = Annotated[Principal, Depends(requires(CHAT_APPS))]


def _shown(link: Link | None) -> dict[str, Any] | None:
    return link.model_dump(mode="json", include={"account", "name", "linked_at"}) if link else None


def chat_app_routes(app: FastAPI, starts: Starts, reach: Reach) -> Reading:
    """`ChatApps` made for the Keystone before are used. What is given back reads the apps' messages."""
    keystone = starts.keystone
    chat_apps: ChatApps = keystone.service("chat_apps", ChatApps)
    talk = Talk(app, chat_apps, starts, reach)
    reading = Reading(talk)
    refuse_with(app, 422, ChatAppError)
    refuse_with(app, 503, ChatAppUnavailableError)

    @app.get("/chat-apps")
    async def there_are(person: Person) -> dict[str, Any]:
        linked = {link.app: link for link in await chat_apps.links(person)}
        return {"apps": [{"name": name, "linked": _shown(linked.get(name))} for name in chat_apps.apps]}

    @app.post("/chat-apps/{name}/code")
    async def code(name: str, person: Person) -> dict[str, Any]:
        """It is shown once: only its hash is kept."""
        if person.token is not None and getattr(starts.provider, "again", None) is None:
            raise ChatAppError("a chat app can't be linked here: you signed in with a token, which is never kept",
                               fix="give the server's auth provider `again`")
        made, until = await chat_apps.code(person, name)
        try:
            address = await chat_apps.app(name).link_address(made)
        except ChatAppUnavailableError as exc:
            log.warning("the address of the bot is not known: %s", exc)
            address = None
        return {"code": made, "until": until, "address": address}

    @app.delete("/chat-apps/{name}")
    async def unlink(name: str, person: Person) -> dict[str, bool]:
        await talk.linking.end(await chat_apps.linked(person, name))
        return {"unlinked": True}

    @app.post("/chat-apps/{name}/updates", include_in_schema=False)
    async def updates(name: str, request: Request) -> dict[str, bool]:
        found = chat_apps.app(name).received(request.headers, await request.body())
        await reading.handled(name, found)
        return {"ok": True}

    return reading
