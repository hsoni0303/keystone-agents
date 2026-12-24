"""The chat apps of a Keystone, and whose account is whose. An account is linked by a code that the person gets where
they are signed in and sends to the bot: it holds for some minutes and once, and is kept as its hash."""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from keystone.chat_apps.adapter import ChatApp, chat_app
from keystone.chat_apps.config import ChatAppsConfig
from keystone.core.chat_apps import Link
from keystone.core.errors import NotFoundError
from keystone.core.hashing import secret_hash
from keystone.core.principal import Principal, kept_person
from keystone.core.project import settings_of
from keystone.core.results import utcnow
from keystone.storage import ChatAppsHere, ChatAppStore, LastingChatApps
from keystone.storage.shared import StoreInUse

if TYPE_CHECKING:
    from keystone.agents import Keystone

LETTERS = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
CODE_LENGTH = 12
MISSES_WITHIN = timedelta(hours=1)


def hashed(code: str) -> str:
    return secret_hash(code.strip().upper())


def is_code(text: str) -> bool:
    return len(text) == CODE_LENGTH and set(text.upper()) <= set(LETTERS)


class ChatApps:
    def __init__(self, keystone: Keystone, config: ChatAppsConfig | Mapping[str, Any] | None = None, *,
                 store: ChatAppStore | None = None, apps: Mapping[str, ChatApp] | None = None) -> None:
        """`config`: the project's `chat_apps:` section unless given. `apps`: apps of your own, by name, beside those
        named there."""
        self.keystone = keystone
        given, _ = settings_of(ChatAppsConfig, "chat_apps", keystone.project, config)
        self.config = given.model_copy(update={"words": given.words.said(keystone.display)})
        self.apps: dict[str, ChatApp] = {name: chat_app(name, app) for name, app in self.config.apps.items()
                                         if app.token is None or app.token.get_secret_value()} | dict(apps or {})
        self.store: StoreInUse[ChatAppStore] = StoreInUse(keystone, store, ChatAppsHere, LastingChatApps)
        keystone.services["chat_apps"] = self

    def __bool__(self) -> bool:
        return self.keystone.features.chat_apps and bool(self.apps)

    def app(self, name: str) -> ChatApp:
        if name not in self.apps:
            raise NotFoundError(f"no chat app '{name}'", fix=f"one of {', '.join(self.apps) or 'none'}")
        return self.apps[name]

    def agent(self, name: str) -> str | None:
        """The agent that answers there, where one is named."""
        return self.config.apps[name].agent if name in self.config.apps else None

    async def code(self, person: Principal, name: str) -> tuple[str, datetime]:
        """A new code for the person to send to the app, and until when it holds. An earlier one is void."""
        self.app(name)
        code, until = "".join(secrets.choice(LETTERS) for _ in range(CODE_LENGTH)), utcnow() + timedelta(
            minutes=self.config.code_minutes)
        await (await self.store()).keep_code(name, hashed(code), kept_person(person), person.hashed_id(), until)
        return code, until

    async def blocked(self, name: str, account: str) -> bool:
        """Whether an account sent too many wrong codes."""
        return await (await self.store()).missed(name, account, MISSES_WITHIN) >= self.config.wrong_codes

    async def whose(self, name: str, account: str, code: str, *, use: bool = False) -> dict[str, Any] | None:
        """The person a code is for, as they are written down. A wrong one is counted. `use`: it holds no more."""
        store = await self.store()
        found = await store.whose_code(name, hashed(code), use=use)
        if found is None:
            await store.missed(name, account, MISSES_WITHIN, more=1)
        return found

    async def link(self, name: str, account: str, called: str, code: str) -> Link | None:
        """Link the account to the person the code is for; None when it holds no more."""
        kept = await self.whose(name, account, code, use=True)
        if kept is None:
            return None
        owner = Principal.model_validate(kept["person"]).hashed_id()
        link = Link(app=name, account=account, owner=owner, person=kept, name=called)
        await (await self.store()).add(link)
        return link

    async def links(self, person: Principal) -> list[Link]:
        return await (await self.store()).links(person.hashed_id())

    async def linked(self, person: Principal, name: str) -> Link:
        found = next((link for link in await self.links(person) if link.app == name), None)
        if found is None:
            raise NotFoundError(f"no account of '{name}' is linked to you")
        return found
