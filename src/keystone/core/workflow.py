"""`workflow:` of an orchestrator: work it writes down in phases, for code to run piece by piece."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict


class WorkflowSettings(Strict):
    pieces: int = Field(default=100, ge=1, description="pieces of work one question may take this way")
    ask_above: int | None = Field(default=20, ge=0, description=(
        "with more pieces than this, the person is asked first; where nobody can be asked, no more than this are run. "
        "null: never ask"))
