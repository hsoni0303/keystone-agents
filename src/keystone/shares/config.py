"""The `shares:` section of keystone.yaml."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from keystone.core.strict import Strict


def _with_key(link: str) -> str:
    if "{key}" not in link:
        raise ValueError("it needs {key}, where the key goes")
    return link


class SharesConfig(Strict):

    open_to: Literal["signed_in", "anyone"] = Field(default="signed_in", description=(
        "who can read a shared chat with its link: people signed in to the same workspace, or anyone who has it"))
    link: Annotated[str, AfterValidator(_with_key)] | None = Field(default=None, description=(
        "the page of your app that shows a shared chat, such as `https://app.example/shared#{key}`: behind a `#` the "
        "key stays out of every server's log"))
    days: int = Field(default=30, ge=1, description="how long a link works when its person doesn't say")
    most_days: int = Field(default=365, ge=1, description="the longest that a person may say")
    most: int = Field(default=100, ge=1, description="links a person may have")
    dir: str = Field(default="var/shares", description="folder for shared copies of files, relative to the project")
