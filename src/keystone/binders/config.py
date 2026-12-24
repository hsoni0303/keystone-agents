"""The `binders:` section of keystone.yaml."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from keystone.core.strict import Strict


class BindersConfig(Strict):

    most: int = Field(default=50, ge=1, description="binders a person may have")
    instructions_chars: int = Field(default=4_000, ge=1, description=(
        "how long the instructions of one may be; agents read them with every question"))
    dir: str = Field(default="var/binders", description="folder for the files in binders, relative to the project")
    max_files: int = Field(default=50, ge=1, description=(
        "files in one binder; how large they may be is said under `files`"))
    memory: Literal["own", "shared"] = Field(default="own", description=(
        "what is remembered of the chats in a binder: kept for that binder alone (`own`), or with what is remembered "
        "of all others (`shared`)"))
