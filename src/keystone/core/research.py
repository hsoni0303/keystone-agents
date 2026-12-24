"""`research:` of an agent: a question looked into over several rounds, on evidence that can be read again."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from keystone.core.strict import Strict


class ResearchSettings(Strict):
    web: bool = Field(default=True, description="searches the web and reads pages, with what `web:` sets up")
    knowledge: list[str] = Field(default_factory=list, description="collections of documents that are searched too")
    member: str | None = Field(default=None, description=(
        "a member that looks into each question as well, with tools of its own: for a database, or a service"))
    ask: Literal["plan", "never"] = Field(default="plan", description=(
        "`plan`: the person sees the questions first and may change them; where nobody can be asked it goes ahead"))
    rounds: int = Field(default=3, ge=1, description="how often what is still open is looked into")
    questions: int = Field(default=16, ge=1, description="questions looked into in all, over all rounds")
    pages: int = Field(default=30, ge=1, description="pages read in all, also where `web.fetch.max_pages` is less")
    model: str | None = Field(default=None, description=(
        "the model that reads the sources and finds what is still open (default: the default one)"))
