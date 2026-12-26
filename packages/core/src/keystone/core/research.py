"""`research:` of an agent: a question looked into over several rounds, on evidence that can be read again."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from keystone.core.strict import Strict


class ResearchSettings(Strict):
    web: bool = Field(default=True, description="searches the web and reads pages, with what `web:` sets up")
    watched: bool | Literal["needed"] = Field(default=False, description=(
        "the pages are opened in the browser of the person's computer (`computer:`), one after the other, where the "
        "person can watch; at a check for persons they are asked to get through it, for three minutes at most. "
        "`needed`: only those that a plain reader is refused, or that show it no text"))
    knowledge: list[str] = Field(default_factory=list, description="collections of documents that are searched too")
    member: str | None = Field(default=None, description=(
        "a member that looks into each question as well, with tools of its own: for a database, or a service"))
    ask: Literal["plan", "never"] = Field(default="plan", description=(
        "`plan`: the person sees the questions first and may change them; where nobody can be asked it goes ahead"))
    rounds: int = Field(default=3, ge=1, description="how often what is still open is looked into")
    questions: int = Field(default=16, ge=1, description="questions looked into in all, over all rounds")
    pages: int = Field(default=30, ge=1, description="pages read in all, also where `web.fetch.max_pages` is less")
    then: list[str] | None = Field(default=None, description=(
        "the tools the agent may use in one round after the findings, before it writes; [] for none (default: all, "
        "as often as it likes)"))
    seconds: float | None = Field(default=None, gt=0, description=(
        "the most a research may take, its answer included: then the next draft goes out with what holds"))
    reach: str | None = Field(default=None, description=(
        "what the places to look in don't have, in a sentence: the agent knows it before it begins"))
    model: str | None = Field(default=None, description=(
        "the model that reads the sources and finds what is still open (default: the default one)"))
