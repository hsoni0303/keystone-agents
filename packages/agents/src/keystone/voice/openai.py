"""Any server with OpenAI's routes for speech: `/audio/transcriptions` and `/audio/speech`."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

import httpx

from keystone.voice.config import Hearing, Speaking
from keystone.voice.providers import HEARS, SOUND_ENDINGS, SPEAKS, Heard, SpeechHttp


@HEARS.register("openai")
class OpenAiHearing:
    def __init__(self, config: Hearing, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.http = SpeechHttp(config, transport)

    async def hear(self, audio: bytes, media_type: str, *, languages: Sequence[str] = (),
                   terms: Sequence[str] = ()) -> Heard:
        fields = {"model": self.http.config.model, "response_format": "json", **self.http.config.options}
        if terms:
            fields["prompt"] = ", ".join(terms)
        if len(languages) == 1:  # the route takes one language, or finds it out by itself
            fields["language"] = languages[0]
        name = f"recording.{SOUND_ENDINGS.get(media_type, 'wav')}"
        said = await self.http.answer("/audio/transcriptions", data=fields, files={"file": (name, audio, media_type)})
        return Heard(str(said.get("text") or "").strip())


@SPEAKS.register("openai")
class OpenAiSpeaking:
    def __init__(self, config: Speaking, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.http = SpeechHttp(config, transport)
        self.rate = config.sample_rate
        names = [config.voices] if isinstance(config.voices, str) else config.voices
        defaults = [config.voice] if isinstance(config.voice, str) else list((config.voice or {}).values())
        self.voices = dict.fromkeys(names or defaults, "")

    async def speak(self, text: str, *, voice: str | None = None, language: str | None = None,
                    format: str = "pcm") -> AsyncIterator[bytes]:
        body = {"model": self.http.config.model, "input": text, "response_format": format, "stream_format": "audio",
                **({"voice": voice} if voice else {})}
        async for chunk in self.http.sound("/audio/speech", body):
            yield chunk
