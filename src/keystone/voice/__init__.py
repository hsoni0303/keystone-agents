"""Speech to text and text to speech: questions asked aloud, checked answers read aloud, and live calls."""

from keystone.voice import openai, qwen
from keystone.voice.aloud import INTERRUPTED, SPOKEN, asked_aloud
from keystone.voice.calls.activity import ACTIVITY, VoiceActivity
from keystone.voice.calls.call import Call
from keystone.voice.calls.lines import CallLines
from keystone.voice.calls.listening import TurnEnd
from keystone.voice.calls.mouth import Ready
from keystone.voice.calls.parts import Line, News, Waiting, Work
from keystone.voice.config import CallsConfig, VoiceConfig
from keystone.voice.languages import language_of
from keystone.voice.providers import (
    HEARS,
    SPEAKS,
    Heard,
    SpeechError,
    SpeechToText,
    SpeechUnavailableError,
    TextToSpeech,
)
from keystone.voice.voice import Voice
from keystone.voice.words import Spoken, spoken

__all__ = ["ACTIVITY", "HEARS", "INTERRUPTED", "SPEAKS", "SPOKEN", "Call", "CallLines", "CallsConfig", "Heard", "Line",
           "News", "Ready", "SpeechError", "SpeechToText", "SpeechUnavailableError", "Spoken", "TextToSpeech",
           "TurnEnd", "Voice", "VoiceActivity", "VoiceConfig", "Waiting", "Work", "asked_aloud", "language_of",
           "openai", "qwen", "spoken"]
