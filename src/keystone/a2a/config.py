"""`a2a:` in keystone.yaml: which agents other agents may call, and who calls. Nothing is served without it."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

NAME = re.compile(r"[A-Za-z0-9_-]+")
WELL_KNOWN = "/.well-known/agent-card.json"
TEXT, MARKDOWN, JSON = "text/plain", "text/markdown", "application/json"
"""What the parts of a message and of an answer are."""


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class CardSkill(_Settings):
    """One thing the agent can do, as callers read it on its card."""

    id: str = Field(description="a short name in one word")
    name: str = Field(default="", description="its name for people (default: from the id)")
    description: str = Field(default="", description="what to ask it for")
    examples: list[str] = Field(default_factory=list, description="requests it answers well")
    tags: list[str] = Field(default_factory=list, description="words to find it by")


class ServedAgent(_Settings):
    path: str | None = Field(default=None, description="where it is served (default: /a2a/<agent>)")
    description: str | None = Field(default=None, description="what it is for, on the card (default: the agent's own)")
    skills: list[CardSkill] = Field(default_factory=list, description=(
        "what is on the card (default: one skill, from the agent's description)"))
    callers: list[str] | None = Field(default=None, description="only these of `a2a.callers` (default: all of them)")

    @field_validator("path")
    @classmethod
    def _path(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"(/[A-Za-z0-9._~-]+)+", value):
            raise ValueError("a path begins with / and does not end with one: /a2a/desk")
        return value


class Caller(_Settings):
    """An app that may call, known by its key (header `X-A2A-Caller-Key`)."""

    key: SecretStr = Field(description="its key, from the environment: `env:NAME`")
    push_urls: list[str] = Field(default_factory=list, description=(
        "addresses it may have the end of a task sent to: each allows what is under it"))

    @field_validator("key")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 16:
            raise ValueError("a caller's key has 16 characters or more: make one with `openssl rand -hex 32`")
        return value

    @field_validator("push_urls")
    @classmethod
    def _addresses(cls, value: list[str]) -> list[str]:
        for url in value:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query:
                raise ValueError(f"'{url}' is no address to send to: write https://host/path/")
        return value


class A2AConfig(_Settings):
    """Agents here that other agents may call over A2A, each as the person who asks."""

    serve: dict[str, ServedAgent] = Field(default_factory=dict, description=(
        "the agents other agents may call: names, or each name with its settings"))
    callers: dict[str, Caller] = Field(default_factory=dict, description="the apps that may call, by name")
    require_caller: bool = Field(default=True, description=(
        "only known callers; off: any app that comes with a person's valid token"))
    url: str | None = Field(default=None, description=(
        "this server's address as callers reach it, for the card (default: the one the request came to)"))
    inline_file_bytes: int = Field(default=1_000_000, ge=0, description=(
        "a file up to this size goes in the answer itself; a larger one as an address to fetch it from"))
    status_seconds: float = Field(default=1.0, ge=0, description="least time between two lines on how the work goes")
    push_networks: list[str] = Field(default_factory=list, description=(
        "networks of your own that `push_urls` may be in, as 10.0.0.0/8 (default: public addresses only)"))

    @field_validator("serve", mode="before")
    @classmethod
    def _names(cls, value: Any) -> Any:
        """A list of names serves each as it comes."""
        return {name: {} for name in value} if isinstance(value, list) else \
            {name: about or {} for name, about in value.items()} if isinstance(value, dict) else value

    @field_validator("callers")
    @classmethod
    def _caller_names(cls, value: dict[str, Caller]) -> dict[str, Caller]:
        if wrong := [name for name in value if not NAME.fullmatch(name)]:
            raise ValueError(f"a caller's name is letters, digits, '_' and '-' (got {', '.join(wrong)})")
        return value

    @model_validator(mode="after")
    def _apart(self) -> A2AConfig:
        paths = [self.path(name) for name in self.serve]
        if twice := sorted({p for p in paths if paths.count(p) > 1}):
            raise ValueError(f"two agents are served at {', '.join(twice)}")
        return self

    def path(self, agent: str) -> str:
        return self.serve[agent].path or f"/a2a/{agent}"

    def callers_of(self, agent: str) -> dict[str, Caller]:
        """The apps that may call this agent."""
        named = self.serve[agent].callers
        return self.callers if named is None else {k: v for k, v in self.callers.items() if k in named}
