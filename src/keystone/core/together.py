"""`together:` of an orchestrator: how the agents of its team work with each other beyond one request and one report.
Each part is off until it is named, and costs what its own text says."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from keystone.core.strict import Strict


class AskAgain(Strict):
    rounds: int = Field(default=3, ge=1, description="follow-ups one call may get in one question")
    within: Literal["question", "chat"] = Field(default="question", description=(
        "`question`: until the answer is given; `chat`: in the chat's next questions too"))
    keep: int = Field(default=8, ge=1, description=(
        "with `within: chat`, how many calls stay to be asked, the latest first"))


class Notes(Strict):
    most: int = Field(default=4, ge=1, description="notes and questions one call may send")
    chars: int = Field(default=600, ge=1, description="the longest one")
    wait_seconds: float = Field(default=60, ge=0, description="how long a question waits for its answer; 0: never")


class Board(Strict):
    suggestions: int = Field(default=2, ge=0, description="further pieces of work one member call may suggest")


class Together(Strict):
    """`true` alone switches all three on, and `true` under a name that one."""

    ask_again: AskAgain | None = Field(default=None, description=(
        "the tool `ask_again`: a follow-up to a member that still has what it read and reported. Costs the lead one "
        "tool to read, and nothing more until it is used; then the member's earlier messages are sent again"))
    notes: Notes | None = Field(default=None, description=(
        "the tools `tell_member` and `ask_member`: members that work beside each other pass on findings and ask. Costs "
        "every member two tools to read, and a model call for each note it writes"))
    board: Board | None = Field(default=None, description=(
        "every piece of the team's work, sent to clients as it moves and shown to each member that begins, with the "
        "tool `suggest_step`. Costs every member one tool and a line for each piece to read"))

    @model_validator(mode="before")
    @classmethod
    def _switches(cls, data: Any) -> Any:
        if isinstance(data, bool):
            data = dict.fromkeys(cls.model_fields, data)
        if not isinstance(data, dict):
            return data
        return {name: {} if value is True else None if value is False else value for name, value in data.items()}

    @property
    def on(self) -> bool:
        return any((self.ask_again, self.notes, self.board))
