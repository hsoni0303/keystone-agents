"""The `voice:` section of keystone.yaml."""

from __future__ import annotations

from typing import Any

from pydantic import Field, SecretStr, field_validator

from keystone.core.plugins import ImplSpec
from keystone.core.principal import Effort
from keystone.core.strict import Strict
from keystone.voice.calls.lines import CallLines


class SpeechServer(Strict):

    provider: str | ImplSpec = Field(default="openai", description=(
        "how the server is spoken to: `openai` (any server with OpenAI's routes for speech), `qwen` (Qwen3-ASR and "
        "Qwen3-TTS on vLLM), a name you registered, or `{impl: pkg.mod:Class}`"))
    base_url: str | None = Field(default=None, description=(
        "the server's address, with its `/v1` (empty: this is off, as where an environment has no such server)"))
    model: str = Field(default="", description="the model's name there")
    api_key: SecretStr | None = Field(default=None, description="the server's key")
    timeout_seconds: float = Field(default=60, gt=0, description="how long one request may take")
    options: dict[str, Any] = Field(default_factory=dict, description=(
        "more fields of each request, as the server knows them"))


class Hearing(SpeechServer):
    """Speech to text."""


class Speaking(SpeechServer):
    """Text to speech."""

    voices: str | list[str] = Field(default_factory=list, description=(
        "the voices people may choose from: names the server knows, or for `qwen` a folder that holds one for each"))
    voice: str | dict[str, str] | None = Field(default=None, description=(
        "the voice when none is asked for, or one for each language: `{en: ada, fr: claire}` (default: the first)"))
    sample_rate: int = Field(default=24_000, gt=0, description="samples a second in what the server sends")


class SpokenAnswers(Strict):
    """How a question that was asked aloud is worked on: its answer is heard, so it comes sooner and starts short."""

    in_parts: bool = Field(default=True, description=(
        "in a call, each sentence is said as soon as it is written and checked, while the next is written; should the "
        "whole answer turn out otherwise, the call says that it corrects itself (false: once all of it is there)"))
    sentences: int = Field(default=3, ge=1, description="sentences at the start of the answer that are read aloud")
    effort: Effort | None = Field(default=None, description=(
        "how hard the models think, where a model has `effort_params` for it: `low` answers sooner and makes more "
        "mistakes that no check finds, as a figure given to the wrong thing (default: as each agent says)"))
    tools_off: list[str] = Field(default_factory=list, description=(
        "tools no agent of the team has for such a question, as ones that take long: `[make_artifact, run_code]`"))


class CallsConfig(Strict):
    """Live calls: a person talks with the agents and may interrupt them."""

    pause_seconds: float = Field(default=0.7, ge=0.3, description=(
        "how long a person is quiet when they are done; shorter answers sooner and cuts people off more often"))
    activity: str | ImplSpec = Field(default="loudness", description=(
        "what hears whether somebody speaks: `loudness`, a name you registered, or `{impl: pkg.mod:Class}` around a "
        "model such as Silero VAD"))
    turn_end: ImplSpec | None = Field(default=None, description=(
        "what decides how long to wait before a turn is over, as `{impl: pkg.mod:Class}` around a model such as "
        "Smart Turn (default: always `pause_seconds`)"))
    tell_after_seconds: float = Field(default=10, gt=0, description=(
        "quiet after which a caller is told what is going on; each time it takes half as long again"))
    model: str | None = Field(default=None, description=(
        "the model that says what words mean that are spoken while agents work: stop, a different question, something "
        "to add, or nothing (default: the default model)"))
    approvals: bool = Field(default=False, description=(
        "an action may be approved by voice, once it was read out to its end and with one of `lines.<language>.yes`; "
        "false: only in the chat"))
    agents: list[str] | None = Field(default=None, description=(
        "who can be called, of the agents people talk to (default: each of them); a call to another is refused"))
    lines: dict[str, CallLines] = Field(default_factory=dict, description=(
        "what a call says by itself, for each language, each line in the place of ours: `{en: {stopped: Stopped.}}` "
        "(there are some for en, de, fr and es; in any other language it says none unless you write them)"))
    most: int = Field(default=1, ge=1, description="calls one person may have at once; a new one ends the oldest")
    most_minutes: float = Field(default=30, gt=0, description="how long one call may last")
    quiet_minutes: float = Field(default=5, gt=0, description=(
        "a call ends when nobody spoke and nothing worked for so long"))
    ticket_seconds: float = Field(default=60, gt=0, description=(
        "how long a ticket to begin a call holds; it works once"))


class VoiceConfig(Strict):

    stt: Hearing | None = Field(default=None, description="speech to text (none: nothing is heard)")
    tts: Speaking | None = Field(default=None, description="text to speech (none: nothing is read aloud)")
    languages: list[str] = Field(default_factory=lambda: ["en"], description=(
        "languages people speak here, as codes: `[en, de]`. Only these are heard and spoken. `[]`: any the model "
        "knows, which it then guesses from a word or two"))
    terms: list[str] = Field(default_factory=list, description=(
        "names and words the model should expect to hear, beside those of the pack's glossary"))
    answers: SpokenAnswers = Field(default_factory=SpokenAnswers, description="how a spoken question is answered")
    calls: CallsConfig | None = Field(default=None, description=(
        "live calls, which need `stt` and `tts` (default: none; `calls: {}` switches them on)"))
    max_bytes: int = Field(default=10_000_000, gt=0, description="size of one recording")
    max_chars: int = Field(default=20_000, gt=0, description="length of one text read aloud; a longer one is refused")

    @field_validator("stt", "tts")
    @classmethod
    def _there(cls, server: SpeechServer | None) -> SpeechServer | None:
        return None if server is not None and server.base_url == "" else server

    @field_validator("languages")
    @classmethod
    def _known(cls, codes: list[str]) -> list[str]:
        from keystone.voice.languages import name_of

        for code in codes:
            name_of(code)
        return codes
