"""Telegram, over its Bot API. Make a bot with @BotFather and give its token. Without `webhook` the server fetches
messages, which works behind any firewall; with it Telegram sends them to
`<webhook>/chat-apps/<name>/updates`, which must be https on port 443, 80, 88 or 8443.

An answer goes out as a rich message made of tags written here, never as Markdown: in Telegram's Markdown "$4.2M and
$3M" is a formula, a picture is fetched from whatever address it names, and a text can hold buttons."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
from collections.abc import Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import httpx

from keystone.chat_apps.adapter import CHAT_APPS, ChatAppUnavailableError, Choice, Incoming, SentFile
from keystone.chat_apps.config import AppConfig
from keystone.core.chat_apps import ChatAppError
from keystone.core.errors import PermissionDeniedError, require_extra
from keystone.core.http import client, read_within

API = "https://api.telegram.org"
WAIT_S = 25
"""How long Telegram waits for something to come before it answers that nothing did."""
LONGEST, LONGEST_PLAIN = 16_000, 4_000
"""Characters of one message: a rich one may have 32,768 with its tags, a plain one 4,096."""
MOST_BLOCKS, MOST_COLUMNS = 200, 20
MOST_FETCHED, MOST_SENT, MOST_PHOTO = 20_000_000, 50_000_000, 10_000_000
TRIES = 4
LONGEST_WAIT_S = 60
SAID_WITH = "x-telegram-bot-api-secret-token"
"""The header in which Telegram says who it is."""
KINDS = ["message", "callback_query", "my_chat_member"]
PHOTOS = {".png", ".jpg", ".jpeg"}
TOKEN = re.compile(r"/bot[^/\s]+/")
UNSENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
"""What happens before Telegram can have taken anything."""

log = logging.getLogger("keystone")


class _NoToken(logging.Filter):
    """httpx logs the address of each request, and Telegram's has the bot's token in it."""

    def filter(self, record: logging.LogRecord) -> bool:
        said = record.getMessage()
        if "/bot" in said:
            record.msg, record.args = TOKEN.sub("/bot…/", said), ()
        return True


logging.getLogger("httpx").addFilter(_NoToken())


@CHAT_APPS.register("telegram")
class Telegram:
    def __init__(self, name: str, config: AppConfig, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if config.token is None:
            raise ChatAppError("Telegram needs the bot's token", fix=f"set chat_apps.apps.{name}.token")
        self.name, self.config, self.transport = name, config, transport
        self.polls = config.webhook is None
        self._token = config.token.get_secret_value()
        self._api = (config.api_url or API).rstrip("/")
        self._bot: str | None = None
        self.secret = hmac.new(self._token.encode(), b"webhook", hashlib.sha256).hexdigest()
        """What Telegram says with each message it sends here, so that nobody else can."""

    async def _call(self, method: str, *, files: Any = None, **fields: Any) -> Any:
        """One method of the API. Asked again when Telegram says to wait or can't be reached. A message is also sent
        again when no answer came: rather twice than never."""
        body: dict[str, Any] = {"data": {k: str(v) for k, v in fields.items()}, "files": files} if files else {
            "json": fields}
        for tried in range(1, TRIES + 1):
            try:
                async with client(timeout=WAIT_S + 15, transport=self.transport, follow=False) as http:
                    response = await http.post(f"{self._api}/bot{self._token}/{method}", **body)
                said = response.json()
            except (httpx.HTTPError, ValueError) as exc:  # its words may have the address, and so the token
                if not (isinstance(exc, UNSENT) or method.startswith("send")):
                    raise ChatAppUnavailableError(f"Telegram gave no answer to {method} ({type(exc).__name__})"
                                                  ) from None
                said = {"description": f"no answer ({type(exc).__name__})", "parameters": {"retry_after": tried}}
            if said.get("ok"):
                return said["result"]
            wait = (said.get("parameters") or {}).get("retry_after")
            if wait is None or tried == TRIES:
                break
            await asyncio.sleep(min(float(wait), LONGEST_WAIT_S))
        kind = ChatAppError if 400 <= int(said.get("error_code") or 500) < 500 and wait is None else (
            ChatAppUnavailableError)
        raise kind(f"Telegram refused {method}: {said.get('description')}")

    async def open(self) -> None:
        if self.config.webhook is None:
            await self._call("deleteWebhook")
        else:
            await self._call("setWebhook", url=f"{self.config.webhook.rstrip('/')}/chat-apps/{self.name}/updates",
                             secret_token=self.secret, allowed_updates=KINDS)

    async def updates(self, after: str | None) -> tuple[list[Incoming], str | None]:
        found = await self._call("getUpdates", timeout=WAIT_S, allowed_updates=KINDS,
                                 **({"offset": int(after)} if after else {}))
        read = [incoming for update in found if (incoming := _read(update)) is not None]
        return read, str(found[-1]["update_id"] + 1) if found else after

    def received(self, headers: Mapping[str, str], body: bytes) -> list[Incoming]:
        if not hmac.compare_digest(headers.get(SAID_WITH, "").encode(), self.secret.encode()):
            raise PermissionDeniedError("this is not from Telegram")
        try:
            found = _incoming(json.loads(body))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ChatAppError("this is no message of Telegram's") from exc
        return [found] if found is not None else []

    async def send(self, account: str, text: str, choices: Sequence[Choice] = ()) -> None:
        parts = in_parts(text, LONGEST)
        for n, part in enumerate(parts, start=1):
            buttons = _buttons(choices if n == len(parts) else ())
            try:
                await self._call("sendRichMessage", chat_id=account, **buttons,
                                 rich_message={"html": as_html(part), "skip_entity_detection": True})
            except ChatAppUnavailableError:
                raise
            except ChatAppError:  # an older server of the API, or a table it can't show: the words still arrive
                plain = in_parts(part, LONGEST_PLAIN)
                for m, piece in enumerate(plain, start=1):
                    await self._call("sendMessage", chat_id=account, text=piece, **(buttons if m == len(plain) else {}),
                                     link_preview_options={"is_disabled": True})

    async def working(self, account: str) -> None:
        await self._call("sendChatAction", chat_id=account, action="typing")

    async def send_file(self, account: str, path: Path, title: str) -> bool:
        data = await asyncio.to_thread(_within, path, MOST_SENT)
        if data is None:
            return False
        photo = path.suffix.lower() in PHOTOS and len(data) <= MOST_PHOTO
        what = "photo" if photo else "document"
        await self._call("sendPhoto" if photo else "sendDocument", files={what: (path.name, data)}, chat_id=account,
                         caption=title[:1000])
        return True

    async def send_voice(self, account: str, sound: bytes) -> None:
        await self._call("sendVoice", files={"voice": ("answer.ogg", sound, "audio/ogg")}, chat_id=account)

    async def fetch(self, file: SentFile, most: int) -> bytes:
        most = min(most, MOST_FETCHED)
        if (file.size or 0) > most:
            raise ChatAppError(f"a file sent here may have {most:,} bytes")
        about = await self._call("getFile", file_id=file.id)
        try:
            async with (client(timeout=60, transport=self.transport, follow=False) as http,
                        http.stream("GET", f"{self._api}/file/bot{self._token}/{about['file_path']}") as response):
                if response.status_code != 200:
                    raise ChatAppUnavailableError(f"Telegram didn't give the file ({response.status_code})")
                data = await read_within(response, most)
        except httpx.HTTPError as exc:
            raise ChatAppUnavailableError(f"Telegram didn't give the file ({type(exc).__name__})") from None
        if data is None:
            raise ChatAppError(f"a file sent here may have {most:,} bytes")
        return data

    async def settle(self, pressed: Incoming, note: str) -> None:
        await self._call("answerCallbackQuery", callback_query_id=pressed.id.partition("-")[2], text=note[:200])
        if pressed.under is not None:
            await self._call("editMessageReplyMarkup", chat_id=pressed.account, message_id=int(pressed.under))

    async def leave(self, chat: str, note: str) -> None:
        try:
            await self._call("sendMessage", chat_id=chat, text=note)
        finally:
            await self._call("leaveChat", chat_id=chat)

    async def link_address(self, code: str) -> str | None:
        if self._bot is None:
            self._bot = (await self._call("getMe"))["username"]
        return f"https://t.me/{self._bot}?start={code}"


def _within(path: Path, most: int) -> bytes | None:
    """A file's bytes, unless it has more than `most`."""
    return path.read_bytes() if path.stat().st_size <= most else None


def _read(update: dict[str, Any]) -> Incoming | None:
    """One of the messages fetched. What can't be read is left out: fetched again and again, it would hold up all."""
    try:
        return _incoming(update)
    except (KeyError, TypeError, AttributeError) as exc:
        log.warning("a message of Telegram's could not be read: %r is missing or of another kind", exc)
        return None


def _incoming(update: dict[str, Any]) -> Incoming | None:
    """What a person did, of the kinds that matter here."""
    if (pressed := update.get("callback_query")) is not None:
        under = pressed.get("message") or {}
        return Incoming(id=f"press-{pressed['id']}", chat=str((under.get("chat") or {}).get("id") or ""),
                        private=(under.get("chat") or {}).get("type") == "private", **_who(pressed["from"]),
                        pressed=str(pressed.get("data") or ""), under=str(under["message_id"]) if under else None)
    if (joined := update.get("my_chat_member")) is not None:
        there = (joined.get("new_chat_member") or {}).get("status") in ("member", "administrator")
        if joined["chat"]["type"] == "private" or not there:
            return None
        return Incoming(id=f"join-{update['update_id']}", chat=str(joined["chat"]["id"]), private=False,
                        **_who(joined["from"]))
    said = update.get("message")
    if said is None or "from" not in said or (said["from"].get("is_bot")):
        return None
    chat, voice = said["chat"], said.get("voice")
    return Incoming(
        id=f"{chat['id']}-{said['message_id']}", chat=str(chat["id"]), private=chat["type"] == "private",
        **_who(said["from"]), text=str(said.get("text") or said.get("caption") or ""), files=tuple(_files(said)),
        voice=SentFile(voice["file_id"], "voice.ogg", voice.get("mime_type") or "audio/ogg", voice.get("file_size"))
        if voice else None, album=said.get("media_group_id"))


def _who(account: dict[str, Any]) -> dict[str, Any]:
    called = f"@{account['username']}" if account.get("username") else str(account.get("first_name") or "")
    return {"account": str(account["id"]), "name": called}


def _files(said: dict[str, Any]) -> list[SentFile]:
    found = []
    if (photos := said.get("photo")):  # the same picture in several sizes, the largest last
        found.append(SentFile(photos[-1]["file_id"], f"photo-{said['message_id']}.jpg", "image/jpeg",
                              photos[-1].get("file_size")))
    for kind in ("document", "audio", "video"):
        if (file := said.get(kind)) is not None:
            found.append(SentFile(file["file_id"], file.get("file_name") or f"{kind}-{said['message_id']}",
                                  file.get("mime_type") or "", file.get("file_size")))
    return found


def _buttons(choices: Sequence[Choice]) -> dict[str, Any]:
    """Each button on a line of its own: options can be long."""
    rows = [[{"text": c.text[:64], "callback_data": c.data}] for c in choices]
    return {"reply_markup": {"inline_keyboard": rows}} if rows else {}


def _reader() -> Any:
    made = require_extra("markdown_it", "chat-apps").MarkdownIt("commonmark", {"html": False}).enable("table").disable(
        "image")
    for part in ("thead_open", "thead_close", "tbody_open", "tbody_close"):  # Telegram's tables have rows only
        made.add_render_rule(part, lambda *_: "")
    return made


def as_html(markdown: str) -> str:
    """An answer in Telegram's tags. What it holds as tags, pictures or formulas stays text."""
    return re.sub(r'(<t[hd]) style="text-align:(\w+)"', r'\1 align="\2"', str(_reader().render(markdown))).strip()


def in_parts(markdown: str, most: int) -> list[str]:
    """A text in messages of at most `most` characters, cut between its paragraphs and tables where they fit."""
    parts: list[str] = []
    for block in _blocks(markdown):
        full = not parts or len(parts[-1]) + len(block) + 2 > most or parts[-1].count("\n") > MOST_BLOCKS
        for piece in _cut(block, most):
            if full:
                parts.append(piece)
            else:
                parts[-1] += "\n\n" + piece
    return parts or [""]


def _blocks(markdown: str) -> list[str]:
    """The paragraphs, lists, tables and code of a text, each as it is written."""
    lines = markdown.splitlines()
    starts = [t.map[0] for t in _reader().parse(markdown) if t.map and t.level == 0 and t.nesting >= 0]
    return ["\n".join(lines[a:b]).strip("\n") for a, b in pairwise([*starts, len(lines)])]


def _cut(block: str, most: int) -> list[str]:
    """A block too long for one message, cut at its lines; a table keeps its heading, code its fence."""
    if len(block) <= most:
        return [block]
    lines = block.splitlines()
    table, code = lines[0].lstrip().startswith("|"), lines[0].startswith("```")
    head, foot = ("\n".join(lines[:2]) + "\n", "") if table else (f"{lines[0]}\n", "\n```") if code else ("", "")
    body = lines[2:] if table else lines[1:-1] if code else lines
    room, found = most - len(head) - len(foot), [""]
    for whole in body:
        for line in [whole[i:i + room] for i in range(0, len(whole), room)] or [""]:
            if found[-1] and len(found[-1]) + len(line) + 1 > room:
                found.append("")
            found[-1] += ("\n" if found[-1] else "") + line
    return [head + piece + foot for piece in found]
