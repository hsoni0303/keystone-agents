"""The `own_agents:` section of keystone.yaml."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from keystone.core.ruling import May
from keystone.core.standing.schedule import Schedule
from keystone.core.strict import Strict


class ReadyAgent(Strict):
    """One that people can start from. They see all of it, and change what they like, before it is theirs."""

    name: str
    does: str = Field(description="what it is for, in a sentence")
    label: str = Field(default="", description="its trade in a word or two, for a list of them")
    instructions: str = Field(default="", description="how it goes about its work")
    tools: list[str] = Field(default_factory=list, description="which of the entry agent's tools it has")
    depth: str | None = Field(default=None, description="a step of `depth:`")
    look: str = Field(default="", description="how your app draws it")
    when: Schedule | None = Field(default=None, description=(
        "when it works by itself, as `{every: day, at: \"08:00\"}`; without a time zone in the person's own"))
    goal: str = Field(default="", description="with `when`: what it does each time (default: what `does` says)")
    tell: Literal["changes", "always"] = Field(default="changes", description=(
        "with `when`: whether it tells only what is new, or something each time"))


class OwnAgentsConfig(Strict):

    entry: str | None = Field(default=None, description=(
        "the agent of the project that stands for all that people make: theirs have some of its tools and all of its "
        "checks (default: the first entry agent)"))
    make: May = Field(default="ask", description=(
        "agents with the tool `make_agent`: `ask`: the person sees the new agent and says yes; `allow`: it is made at "
        "once, also when the agent finds by itself that a job deserves one, unless it works at set times and "
        "`standing.from_chat` asks for those; `never`: only people make agents"))
    messages: int = Field(default=12, ge=0, description=(
        "with the tool `message_agent`: how many messages one question, or one run of a job, may lead to among the "
        "agents, answers aside. 0: they don't write to each other"))
    most: int = Field(default=10, ge=1, description="agents a person may make")
    instructions_chars: int = Field(default=4_000, ge=1, description="how long the instructions of one may be")
    ready: list[ReadyAgent] = Field(default_factory=list, description="agents that people can start from")
    team: bool = Field(default=False, description=(
        "a person can do without agents of the project's team, and have them back: `DELETE` and `PUT /team/{id}`"))
    dir: str = Field(default="var/own-agents", description=(
        "folder for the files given to them, relative to the project"))
    max_files: int = Field(default=50, ge=1, description=(
        "files that one may have; how large they may be is said under `files`"))
