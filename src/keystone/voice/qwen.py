"""Qwen3-ASR and Qwen3-TTS, as vLLM serves them.

Qwen3-ASR is asked through `/chat/completions`, which takes what OpenAI's route for transcriptions can't: words to
expect, several languages that may be spoken, and "nobody spoke". Told one language on the other route, it makes words
out of silence.

Qwen3-TTS speaks with a voice from a clip: a folder for each voice, with the clip (`clip.wav`, `.mp3`, `.flac` or
`.ogg`, some 5 to 15 seconds), what is said in it (`clip.txt`) and `ATTRIBUTION`: whose voice it is, and by what right
you use it. Names of voices the server has built in work too."""

from __future__ import annotations

import base64
import math
import re
import unicodedata
from collections.abc import AsyncIterator, Sequence
from functools import cached_property
from pathlib import Path
from typing import Any

import httpx

from keystone.voice.audio import loud_enough
from keystone.voice.config import Hearing, Speaking
from keystone.voice.languages import code_of, name_of
from keystone.voice.providers import HEARS, SPEAKS, Heard, SpeechError, SpeechHttp, SpeechUnavailableError

NOBODY = "None"
TEXT = "<asr_text>"
SPOKEN = frozenset({"Chinese", "English", "Japanese", "Korean", "German", "French", "Russian", "Portuguese", "Spanish",
                    "Italian"})
"""Languages Qwen3-TTS speaks; for others it makes sounds that mean nothing."""
TRIES = 3
"""Now and then a reading goes wrong: the model repeats itself, or says words of the clip. It then gets longer than the
text can be, the server breaks it off, and it is made anew. So a piece is heard only once it is whole."""
CLIPS = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg"}


def _data_url(data: bytes, media_type: str) -> str:
    return f"data:{media_type};base64,{base64.b64encode(data).decode()}"


@HEARS.register("qwen")
class QwenHearing:
    def __init__(self, config: Hearing, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.http = SpeechHttp(config, transport)

    async def hear(self, audio: bytes, media_type: str, *, languages: Sequence[str] = (),
                   terms: Sequence[str] = ()) -> Heard:
        sound = {"type": "audio_url", "audio_url": {"url": _data_url(audio, media_type)}}
        expect = [{"role": "system", "content": ", ".join(terms)}] if terms else []
        body: dict[str, Any] = {"model": self.http.config.model, "temperature": 0,
                                "messages": [*expect, {"role": "user", "content": [sound]}]}
        if languages:
            names = "|".join(re.escape(name_of(code)) for code in [*dict.fromkeys(languages)])
            body["structured_outputs"] = {"regex": rf"language ({names}|{NOBODY}){TEXT}[\s\S]*"}
        said = await self.http.answer("/chat/completions", json={**body, **self.http.config.options})
        language, _, text = str(said["choices"][0]["message"]["content"] or "").partition(TEXT)
        return Heard(text.strip(), code_of(language.removeprefix("language ").split(",")[0]))


@SPEAKS.register("qwen")
class QwenSpeaking:
    def __init__(self, config: Speaking, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.http = SpeechHttp(config, transport)
        self.rate = config.sample_rate
        self.folder = Path(config.voices) if isinstance(config.voices, str) else None
        self._named = [] if isinstance(config.voices, str) else config.voices

    @cached_property
    def _clips(self) -> dict[str, dict[str, str]]:
        """Of each voice in the folder, what a request says of it."""
        if self.folder is None:
            return {}
        found = {}
        for folder in sorted(p for p in self.folder.iterdir() if p.is_dir()) if self.folder.is_dir() else []:
            clip = next((p for p in sorted(folder.glob("clip.*")) if p.suffix in CLIPS), None)
            missing = [n for n in ("clip.txt", "ATTRIBUTION") if not (folder / n).is_file()]
            if clip is None or missing:
                raise SpeechError(f"the voice '{folder.name}' lacks {', '.join(missing) or 'its clip'}",
                                  fix="a voice is a folder with clip.wav, clip.txt (what is said) and ATTRIBUTION")
            found[folder.name] = {"ref_audio": _data_url(loud_enough(clip.read_bytes()), CLIPS[clip.suffix]),
                                  "ref_text": (folder / "clip.txt").read_text(encoding="utf-8").strip()}
        if not found:
            raise SpeechError(f"there are no voices in {self.folder}", fix="add a folder for each voice")
        return found

    @cached_property
    def voices(self) -> dict[str, str]:
        if self.folder is None:
            return dict.fromkeys(self._named, "")
        return {name: (self.folder / name / "ATTRIBUTION").read_text(encoding="utf-8").strip() for name in self._clips}

    async def speak(self, text: str, *, voice: str | None = None, language: str | None = None,
                    format: str = "pcm") -> AsyncIterator[bytes]:
        spoken = name_of(language) if language else "Auto"
        if language and spoken not in SPOKEN:
            raise SpeechError(f"this voice does not speak {spoken}", fix=f"it speaks {', '.join(sorted(SPOKEN))}")
        clip = self._clips.get(voice or "")
        how = {"task_type": "Base", **clip} if clip else {"voice": voice} if voice else {}
        body = {"model": self.http.config.model, "input": text, "response_format": format, "language": spoken,
                "max_new_tokens": _most_sound(text), **how}
        for left in reversed(range(TRIES)):
            try:  # the same seed would go wrong the same way
                sound = b"".join([chunk async for chunk in self.http.sound("/audio/speech", {"seed": left, **body})])
            except SpeechUnavailableError:
                if not left:
                    raise
            else:
                yield sound
                return


def _most_sound(text: str) -> int:
    """About twice the sound the text takes when it is read well; 12.5 tokens are a second."""
    return 25 + math.ceil(sum(8 if c.isdigit() else 4.5 if unicodedata.east_asian_width(c) in "WF" else 1.3
                              for c in text))
