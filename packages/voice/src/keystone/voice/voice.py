"""A voice, for a Keystone or by itself: it hears what people say and reads answers aloud."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractContextManager, nullcontext
from functools import cached_property, partial
from typing import TYPE_CHECKING, Any

from keystone.core.display import DEFAULT_DISPLAY
from keystone.core.project import settings_of
from keystone.core.run import RunContext
from keystone.core.state import SPOKEN
from keystone.voice.aloud import INTERRUPTED, Quicker, asked_aloud, heard_note
from keystone.voice.audio import in_order, wav_head
from keystone.voice.config import Speaking, SpeechServer, VoiceConfig
from keystone.voice.languages import language_of
from keystone.voice.providers import (
    SOUND_ENDINGS,
    Heard,
    SpeechError,
    SpeechToText,
    TextToSpeech,
    hears,
    speaks,
)
from keystone.voice.words import Spoken, pieces, spoken

if TYPE_CHECKING:
    from keystone.agents import Keystone
    from keystone.agents.build import Builder
    from keystone.core.specs import AgentSpec

MOST_TERMS = 300
"""Words a model is told to expect: more take its time and don't help."""


class Voice:
    def __init__(self, keystone: Keystone | None = None, config: VoiceConfig | Mapping[str, Any] | None = None, *,
                 stt: SpeechToText | None = None, tts: TextToSpeech | None = None) -> None:
        """`config`: the project's `voice:` section unless given. `stt`, `tts`: your own engines, used instead of the
        servers named there. Without a `keystone` it hears and reads, and knows no glossary."""
        self.keystone = keystone
        self.project = keystone.project if keystone is not None else None
        self.pack = keystone.pack if keystone is not None else None
        self.display = keystone.display if keystone is not None else DEFAULT_DISPLAY
        self.config, on = settings_of(VoiceConfig, "voice", self.project, config)
        self._stt, self._tts = stt, tts
        if keystone is None:
            return
        keystone.services["voice"] = self
        if on or stt or tts:  # a client may also hear by itself, and only say that it did
            keystone.builder.notes.append(heard_note(self.config.answers))
            keystone.builder.extra_middleware.append(self._quicker)
            keystone.builder.forget()

    def __bool__(self) -> bool:
        allowed = self.keystone is None or self.keystone.features.voice
        return allowed and (self.can_hear or self.can_speak)

    @property
    def can_hear(self) -> bool:
        return self._stt is not None or self.config.stt is not None

    @property
    def can_speak(self) -> bool:
        return self._tts is not None or self.config.tts is not None

    @property
    def can_call(self) -> bool:
        return self.config.calls is not None and self.can_hear and self.can_speak

    @cached_property
    def stt(self) -> SpeechToText:
        if self._stt is not None:
            return self._stt
        if self.config.stt is None:
            raise SpeechError("nothing here turns speech into text", fix="set voice.stt")
        return hears(self.config.stt)

    @cached_property
    def tts(self) -> TextToSpeech:
        if self._tts is not None:
            return self._tts
        if self.config.tts is None:
            raise SpeechError("nothing here reads aloud", fix="set voice.tts")
        return speaks(self._placed(self.config.tts))

    def _placed(self, config: Speaking) -> Speaking:
        """A folder of voices is found from the project's own."""
        if not isinstance(config.voices, str) or self.project is None:
            return config
        return config.model_copy(update={"voices": str(self.project.root / config.voices)})

    @cached_property
    def terms(self) -> list[str]:
        """Names and words to expect: those of the section, then those of the pack's glossary."""
        known = [name for term in (self.pack.glossary.terms if self.pack else []) for name in (term.term, *term.also)]
        return list(dict.fromkeys([*self.config.terms, *known]))[:MOST_TERMS]

    async def hear(self, audio: bytes, media_type: str = "audio/wav", *, language: str | None = None) -> Heard:
        """What was said in a recording; its text is empty where nobody spoke. The recording is kept nowhere."""
        kind = media_type.partition(";")[0].strip().lower()
        if kind not in SOUND_ENDINGS:
            raise SpeechError(f"'{kind}' is no recording that is taken here",
                              fix=f"send {', '.join(dict.fromkeys(SOUND_ENDINGS.values()))}, with its media type")
        if len(audio) > self.config.max_bytes:
            raise SpeechError(f"a recording may have {self.config.max_bytes:,} bytes", fix="say it in parts")
        languages = self.config.languages
        if language and languages and language not in languages:
            raise SpeechError(f"'{language}' is not spoken here", fix=f"one of {', '.join(languages)}")
        with self._watched(self.stt, self.config.stt):
            heard = await self.stt.hear(audio, kind, languages=[language] if language else languages, terms=self.terms)
        return heard if heard.language or not heard.text else Heard(heard.text, self.language(heard.text))

    def language(self, text: str) -> str:
        return language_of(text, self.config.languages)

    def words(self, answer: str, *, short: bool = False, language: str | None = None) -> Spoken:
        """A checked answer as it is read aloud. `short`: its opening only."""
        return spoken(answer, self.display, language or self.language(answer),
                      most=self.config.answers.sentences if short else None)

    def voice(self, name: str | None, language: str) -> str | None:
        """The voice asked for, or the default one for the language."""
        voices, default = self.tts.voices, self.config.tts.voice if self.config.tts else None
        name = name or (default.get(language) if isinstance(default, dict) else default)
        if name and voices and name not in voices:
            raise SpeechError(f"there is no voice '{name}'", fix=f"one of {', '.join(voices)}")
        return name or next(iter(voices), None)

    async def read(self, words: Spoken, *, voice: str | None = None, language: str | None = None, format: str = "wav"
                   ) -> AsyncIterator[bytes]:
        """The sound of the words, as it is made. `wav` and `pcm` come a piece at a time, the first after a sentence;
        any other format, where the engine has it, is one file made at once."""
        if not words.text:
            raise SpeechError("there is nothing to read aloud", fix="what there is, is on the screen")
        if len(words.text) > self.config.max_chars:
            raise SpeechError(f"a text read aloud may have {self.config.max_chars:,} characters",
                              fix="have only its opening read")
        language = language or self.language(words.text)
        say = partial(self.tts.speak, voice=self.voice(voice, language), language=language)
        if format == "wav":
            yield wav_head(self.tts.rate)
        sound = in_order(partial(say, piece, format="pcm") for piece in pieces(words)) if format in ("wav", "pcm") \
            else say(words.text, format=format)
        with self._watched(self.tts, self.config.tts):
            async for chunk in sound:
                yield chunk

    def _watched(self, engine: object, server: SpeechServer | None) -> AbstractContextManager[None]:
        """Whoever counts the calls to models counts this one."""
        seen = self.keystone.services.get("observability") if self.keystone is not None else None
        model = server.model if server is not None else ""
        return seen.watch.calling(model or type(engine).__name__, "voice") if seen else nullcontext()

    def asked(self, ctx: RunContext, *, interrupted: str | None = None) -> RunContext:
        """The context of a question that was spoken: `await ks.ask(text, context=voice.asked(ks.context(user)))`.
        `interrupted`: how much of the answer before it they had heard, when they spoke while it was read."""
        ctx.services.update(asked_aloud({SPOKEN: True, INTERRUPTED: interrupted}))
        return ctx

    def _quicker(self, spec: AgentSpec, builder: Builder) -> list[Any]:
        effort, model = self.config.answers.effort, getattr(spec, "model", None)
        quick = builder.models.get(model, effort) if effort else None
        return [Quicker(self.config.answers, quick)]
