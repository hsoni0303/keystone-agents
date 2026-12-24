"""What a speech server is to keystone: something that hears, and something that speaks. An engine of your own is a
class with one of these shapes, named with `{impl: pkg.mod:Class}`, registered under a name, or given to `Voice`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import httpx

from keystone.core.errors import KeystoneError
from keystone.core.http import bearer, client
from keystone.core.plugins import ImplSpec, Registry, build_impl, registry
from keystone.voice.config import Hearing, Speaking, SpeechServer

SOUND_ENDINGS = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/ogg": "ogg", "audio/opus": "ogg",
                 "audio/webm": "webm", "video/webm": "webm", "audio/mpeg": "mp3", "audio/mp3": "mp3",
                 "audio/mp4": "m4a", "video/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a", "audio/aac": "aac",
                 "audio/flac": "flac", "audio/x-flac": "flac"}
"""Recordings that are taken, by media type: what browsers, phones and chat apps make."""


class SpeechError(KeystoneError):
    code = "speech.refused"


class SpeechUnavailableError(SpeechError):
    """The speech server doesn't answer, or not well."""

    code = "speech.unavailable"


@dataclass(frozen=True)
class Heard:
    text: str
    """What was said; empty when nobody spoke."""
    language: str | None = None
    """Its language's code, where the engine tells it."""


@runtime_checkable
class SpeechToText(Protocol):
    async def hear(self, audio: bytes, media_type: str, *, languages: Sequence[str] = (),
                   terms: Sequence[str] = ()) -> Heard:
        """The words of a recording. `languages`: those that may be spoken (none: any); `terms`: names and words to
        expect."""
        ...


@runtime_checkable
class TextToSpeech(Protocol):
    @property
    def voices(self) -> Mapping[str, str]:
        """The voices there are, each with where it comes from (empty: nothing to say)."""
        ...

    @property
    def rate(self) -> int:
        """Samples a second of `pcm`."""
        ...

    def speak(self, text: str, *, voice: str | None = None, language: str | None = None,
              format: str = "pcm") -> AsyncIterator[bytes]:
        """The text as sound, as it is made: `pcm` (16 bits, one channel) or a file of the kind `format` names."""
        ...


HEARS: Registry[Callable[[Hearing], SpeechToText]] = registry("speech_to_text")
SPEAKS: Registry[Callable[[Speaking], TextToSpeech]] = registry("text_to_speech")


def hears(config: Hearing) -> SpeechToText:
    made = build_impl(config.provider) if isinstance(config.provider, ImplSpec) else HEARS.get(config.provider)(config)
    if not isinstance(made, SpeechToText):
        raise SpeechError(f"'{config.provider}' hears nothing", fix="give it `hear`, as in SpeechToText")
    return made


def speaks(config: Speaking) -> TextToSpeech:
    made = build_impl(config.provider) if isinstance(config.provider, ImplSpec) else SPEAKS.get(config.provider)(config)
    if not isinstance(made, TextToSpeech):
        raise SpeechError(f"'{config.provider}' says nothing", fix="give it `speak`, `voices` and `rate`, as in "
                                                                  "TextToSpeech")
    return made


class SpeechHttp:
    """Requests to a speech server. What it answers to a refusal is not passed on: it may repeat what was said."""

    def __init__(self, config: SpeechServer, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not config.base_url or not config.model:
            raise SpeechError("a speech server needs `base_url` and `model`", fix="set both under voice.stt or .tts")
        self.config, self.transport = config, transport
        self.url = config.base_url.rstrip("/")

    def _client(self) -> httpx.AsyncClient:
        key = self.config.api_key
        return client(timeout=self.config.timeout_seconds, transport=self.transport, follow=False,
                      headers=bearer(key) or None)

    async def answer(self, path: str, **request: Any) -> Any:
        """What the server says to a request, whole."""
        async with self._sent(path, **request) as response:
            await response.aread()
            return response.json()

    async def sound(self, path: str, body: Mapping[str, Any]) -> AsyncIterator[bytes]:
        """What the server sends, as it comes."""
        async with self._sent(path, json={**body, **self.config.options}) as response:
            async for chunk in response.aiter_bytes():
                yield chunk

    @asynccontextmanager
    async def _sent(self, path: str, **request: Any) -> AsyncIterator[httpx.Response]:
        try:
            async with self._client() as http, http.stream("POST", self.url + path, **request) as response:
                if response.status_code >= 400:
                    raise _refused(response.status_code)
                yield response
        except (httpx.HTTPError, ValueError) as exc:
            raise SpeechUnavailableError(f"the speech server gave no answer ({type(exc).__name__})",
                                         fix="try again shortly") from exc


def _refused(status: int) -> SpeechError:
    if status in (400, 413, 415, 422):
        return SpeechError(f"the speech server can't work with this ({status})",
                           fix="check the recording's format, or the voice and the model's options")
    return SpeechUnavailableError(f"the speech server answered {status}",
                                  fix="check voice.stt or voice.tts: address, model and key" if status < 429
                                  else "try again shortly")
