"""The `own_agents:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict


class OwnAgentsConfig(Strict):

    entry: str | None = Field(default=None, description=(
        "the agent of the project that stands for all that people make: theirs have some of its tools and all of its "
        "checks (default: the first entry agent)"))
    most: int = Field(default=10, ge=1, description="agents a person may make")
    instructions_chars: int = Field(default=4_000, ge=1, description="how long the instructions of one may be")
    team: bool = Field(default=False, description=(
        "a person can do without agents of the project's team, and have them back: `DELETE` and `PUT /team/{id}`"))
    dir: str = Field(default="var/own-agents", description=(
        "folder for the files given to them, relative to the project"))
    max_files: int = Field(default=50, ge=1, description=(
        "files that one may have; how large they may be is said under `files`"))
