"""`memory:` in `keystone.yaml`: what is remembered of each person. Nothing is, until this section is there."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator

from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict
from keystone.core.words import phrase


class _Settings(Strict):

    enabled: bool = Field(default=True, description="false: this kind is neither kept nor read")


class MeaningsConfig(_Settings):
    """What a word means to the person: "our big customers" are the twenty that buy most."""

    most: int = Field(default=100, ge=1, description="meanings kept for one person")
    shown: int = Field(default=8, ge=1, description="meanings a question can bring along, those it touches first")
    max_chars: int = Field(default=400, ge=20, description="the longest meaning")


class PartConfig(Strict):
    """One part of what is learned about a person."""

    about: str = Field(description="what belongs in it, as the model that learns reads it")
    label: str | None = Field(default=None, description="its name as people read it (default: from its key)")
    most: int = Field(default=6, ge=1, description="lines it holds")
    days: int = Field(default=1, ge=1, description=(
        "on how many different days they must have asked about something before it is learned"))


def _parts() -> dict[str, PartConfig]:
    return {
        "person": PartConfig(label=phrase("About you"), most=10, about=(
            "who they are, what they do and look after, only as they say it of themselves")),
        "interests": PartConfig(label=phrase("What you come back to"), most=8, days=2, about=(
            "places, people, things and measures they asked about on more than one day")),
        "habits": PartConfig(label=phrase("What you often ask"), most=5, days=2, about=(
            "a question they asked on more than one day, in whatever words, with when they ask it if that is regular")),
        "style": PartConfig(label=phrase("How you like answers"), most=5, about=(
            "how they want to be answered, only as their own words say it: short, a table first, in German")),
        "open": PartConfig(label=phrase("Still open"), most=4, about=(
            "what they say themselves they still have to find out, decide or come back to")),
    }


class ProfileConfig(_Settings):
    """Who the person is and how they like to work: lines they asked to be remembered, and lines learned from their
    questions."""

    learn: bool = Field(default=True, description=(
        "a model call after a chat learns from the person's own questions; false: only what they ask to be remembered"))
    model: str | None = Field(default=None, description="the model that learns (default: `default_model`)")
    every: int = Field(default=3, ge=1, description="questions gathered before it learns from them")
    after_hours: float = Field(default=24, gt=0, description="or this long after it last did, when there is one")
    parts: dict[str, PartConfig] = Field(default_factory=_parts, description="what may be learned, by part")
    most: int = Field(default=30, ge=1, description="lines kept because the person asked")
    max_chars: int = Field(default=300, ge=20, description="the longest line")


class PastChatsConfig(_Settings):
    """The person's earlier questions with their answers, found again by `recall_chats`."""

    embeddings: str | ImplSpec | None = Field(default=None, description=(
        "a model under `models:` that makes vectors, or your own LangChain Embeddings: search by meaning too "
        "(default: by words only)"))
    meaning: float = Field(default=0.6, ge=0, le=1, description="the weight of meaning against words")
    hits: int = Field(default=10, ge=1, description="answers a search brings back")
    answer_chars: int = Field(default=2000, ge=200, description="of each answer, what a search shows")
    keep_days: int | None = Field(default=None, ge=1, description="days an answer is kept (default: until deleted)")


class NotebookConfig(_Settings):
    """What each agent notes for itself about its work with the person."""

    most: int = Field(default=15, ge=1, description="lines one agent keeps for one person; it reads all of them always")
    max_chars: int = Field(default=240, ge=20, description="the longest line")


class MemoryConfig(Strict):

    meanings: MeaningsConfig = Field(default_factory=MeaningsConfig, description="the person's own meaning of a word")
    profile: ProfileConfig = Field(default_factory=ProfileConfig, description="who they are and how they work")
    past_chats: PastChatsConfig = Field(default_factory=PastChatsConfig, description="their earlier questions")
    notebook: NotebookConfig | None = Field(default=None, description=(
        "a notebook that each agent people talk to keeps of its own work, `{}` for the defaults (default: none)"))
    kinds: dict[str, ImplSpec] = Field(default_factory=dict, description=(
        "kinds of your own by name: `{impl: pkg.mod:Kind, config: {...}}`"))
    never: dict[str, str] = Field(default_factory=dict, description=(
        "what is never remembered, whoever asks: a name for it, as the person reads it, and a regular expression that "
        "finds it (upper and lower case are the same): `{what you own: '\\b(own|hold)\\b.*\\bshares\\b'}`"))
    confirm: Literal["ask", "own_words", "never"] = Field(default="ask", description=(
        "whether the person is asked before an agent keeps something: always (`ask`), only for what their own words "
        "don't say (`own_words`; a meaning is always asked about), or `never`"))

    @field_validator("never")
    @classmethod
    def _expressions(cls, never: dict[str, str]) -> dict[str, str]:
        for name, pattern in never.items():
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"never.{name} is no regular expression: {exc}") from None
        return never
