"""What a chat app is to keystone. An app of your own is a class of this shape, named with `kind: {impl: ...}` or
registered under a name. It says who wrote what and carries messages; whose account it is and what is answered are not
its concern."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from keystone.chat_apps.config import AppConfig
from keystone.core.chat_apps import ChatAppError
from keystone.core.plugins import ImplSpec, Registry, build_impl, registry


class ChatAppUnavailableError(ChatAppError):
    """The app doesn't answer, or not well."""

    code = "chat_app.unavailable"


@dataclass(frozen=True)
class SentFile:
    """A file that someone sent, by the id the app has for it."""

    id: str
    name: str
    media_type: str = ""
    size: int | None = None


@dataclass(frozen=True)
class Choice:
    """A button under a message. `data` comes back when it is pressed: at most 64 characters."""

    text: str
    data: str


@dataclass(frozen=True)
class Incoming:
    """Something a person did: wrote, sent a file or a voice message, or pressed a button."""

    id: str
    """The same whenever the app delivers it again."""
    account: str
    chat: str
    """Where it was written; answers to the account go to its own private chat."""
    private: bool = True
    name: str = ""
    """What the app calls the account: "@ana"."""
    text: str = ""
    files: tuple[SentFile, ...] = ()
    voice: SentFile | None = None
    pressed: str | None = None
    """The `data` of a button."""
    under: str | None = None
    """The message that the button stands under."""
    album: str | None = None
    """What files sent together have in common, where the app delivers each by itself."""


@runtime_checkable
class ChatApp(Protocol):
    polls: bool
    """Whether this server fetches the messages (`updates`); else the app sends them (`received`)."""

    async def open(self) -> None:
        """Called once before anything else: ask to be sent messages, or no longer."""
        ...

    async def updates(self, after: str | None) -> tuple[list[Incoming], str | None]:
        """What came after a position, waiting a while for something to come, and the new position."""
        ...

    def received(self, headers: Mapping[str, str], body: bytes) -> list[Incoming]:
        """What a request to the webhook says. Raises `PermissionDeniedError` when it isn't the app's."""
        ...

    async def send(self, account: str, text: str, choices: Sequence[Choice] = ()) -> None:
        """Write to the account, in Markdown; a long text in several messages, the buttons under the last."""
        ...

    async def working(self, account: str) -> None:
        """Show for a few seconds that an answer is being worked on."""
        ...

    async def send_file(self, account: str, path: Path, title: str) -> bool:
        """False: the app doesn't take a file of this size."""
        ...

    async def send_voice(self, account: str, sound: bytes) -> None:
        """A voice message: Opus in an Ogg file."""
        ...

    async def fetch(self, file: SentFile, most: int) -> bytes:
        """The bytes of a file that was sent; `ChatAppError` when it has more than `most`."""
        ...

    async def settle(self, pressed: Incoming, note: str) -> None:
        """A button was pressed: say what came of it, and take the buttons away."""
        ...

    async def leave(self, chat: str, note: str) -> None:
        """Say why, and leave a chat that isn't private."""
        ...

    async def link_address(self, code: str) -> str | None:
        """An address that opens the app and sends it the code, where the app has such."""
        ...


CHAT_APPS: Registry[Callable[[str, AppConfig], ChatApp]] = registry("chat_apps")


def chat_app(name: str, config: AppConfig) -> ChatApp:
    kind = config.kind or name
    made = build_impl(kind) if isinstance(kind, ImplSpec) else CHAT_APPS.get(kind)(name, config)
    if not isinstance(made, ChatApp):
        raise ChatAppError(f"'{kind}' is no chat app", fix="give it what keystone.chat_apps.ChatApp names")
    return made
