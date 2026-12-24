"""Voice over HTTP, for a client with a button to talk and one to listen:

- `GET /speech`: what there is here: whether it hears and speaks, the voices and whose they are, the languages;
- `POST /speech/transcribe` with a recording as the request's body and its media type: `{"text", "language"}`. The
  client shows the text and sends it as a question with `forwardedProps.spoken: true`, and `.interrupted` with what
  they had heard of the last answer when they spoke into it;
- `GET /threads/{thread_id}/messages/{message_id}/speech`: an answer read aloud (`last`: the newest one), as WAV while
  it is made. `?short=true`: its opening only. The header `X-Speech-More: true` says that more is on the screen.

A recording is kept nowhere. Only answers this server has are read aloud: they are checked, and the caller's own."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import StreamingResponse

from keystone.core.answers import question_id
from keystone.core.errors import NotFoundError
from keystone.core.principal import Principal, thread_key
from keystone.server.capabilities import VOICE, requires
from keystone.server.chat_state import public_chat
from keystone.server.errors import body_within, refuse_with
from keystone.voice import SpeechError, SpeechUnavailableError, Voice

if TYPE_CHECKING:
    from keystone.agents import Keystone

Person = Annotated[Principal, Depends(requires(VOICE))]
LAST = "last"
MEDIA_TYPES = {"wav": "audio/wav", "pcm": "audio/pcm", "opus": "audio/ogg", "mp3": "audio/mpeg", "flac": "audio/flac"}


async def started(sound: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """The sound once its beginning is there: what goes wrong before that is still answered as an error."""
    parts = [await anext(sound), await anext(sound, b"")]

    async def all_of() -> AsyncIterator[bytes]:
        async with aclosing(sound):  # type: ignore[type-var]
            for part in parts:
                yield part
            async for part in sound:
                yield part

    return all_of()


async def answer_of(keystone: Keystone, person: Principal, thread_id: str, message_id: str) -> str:
    """An answer of the person's chat, by its own id or that of its question."""
    said = (await public_chat(keystone, None, thread_key(person, thread_id)))["messages"]
    for message in reversed(said):
        if message.role == "assistant" and message_id in (LAST, message.id, question_id(message.id)):
            return str(message.content)
    raise NotFoundError("there is no such answer in this chat", fix="give its id as the chat's messages have it")


def speech_routes(app: FastAPI, keystone: Keystone) -> None:
    """A `Voice` made for the Keystone before is used."""
    voice: Voice = keystone.service("voice", Voice)
    refuse_with(app, 422, SpeechError)
    refuse_with(app, 503, SpeechUnavailableError)

    @app.get("/speech")
    async def there_is(person: Person) -> dict[str, Any]:
        voices = voice.tts.voices if voice.can_speak else {}
        return {"hears": voice.can_hear, "speaks": voice.can_speak, "languages": voice.config.languages,
                "voices": [{"name": name, "from": whose} for name, whose in voices.items()]}

    @app.post("/speech/transcribe")
    async def transcribe(request: Request, person: Person, language: str | None = None) -> dict[str, Any]:
        audio = await body_within(request, voice.config.max_bytes, SpeechError.code, "a recording")
        heard = await voice.hear(audio, request.headers.get("content-type", ""), language=language)
        return {"text": heard.text, "language": heard.language}

    @app.get("/threads/{thread_id}/messages/{message_id}/speech")
    async def read_aloud(thread_id: str, message_id: str, person: Person, short: bool = False,
                         by: Annotated[str | None, Query(alias="voice")] = None, language: str | None = None,
                         format: str = "wav") -> StreamingResponse:
        if format not in MEDIA_TYPES:
            raise SpeechError(f"'{format}' is no format of sound here", fix=f"one of {', '.join(MEDIA_TYPES)}")
        answer = await answer_of(keystone, person, thread_id, message_id)
        language = language or voice.language(answer)
        words = voice.words(answer, short=short, language=language)
        sound = await started(voice.read(words, voice=by, language=language, format=format))
        return StreamingResponse(sound, media_type=MEDIA_TYPES[format], headers={
            "X-Speech-More": str(words.more).lower(), "Content-Language": language,
            "X-Audio-Sample-Rate": str(voice.tts.rate), "Cache-Control": "private, no-store"})
