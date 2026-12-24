"""The kinds of request a pack has (`requests.yaml`): what each one holds, and who may approve it."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, model_validator

from keystone.core.strict import Strict


class RequestField(Strict):
    label: str | None = None
    type: Literal["text", "number", "date"] = "text"
    required: bool = True
    unit: str | None = None
    """The unit it is in. Data in another kind of unit is refused."""
    names: str | None = None
    """The master list (`data_rules.yaml`) it is a code of: a name is read as its code, and shown with it."""
    choices: list[str] = Field(default_factory=list)
    above: float | None = None
    at_most: float | None = None
    total: bool = False
    """Of a line's field: the request shows its sum."""

    @model_validator(mode="after")
    def _figures_only(self) -> RequestField:
        if self.type != "number" and (self.total or self.above is not None or self.at_most is not None):
            raise ValueError("total, above and at_most need `type: number`")
        return self


class Approvers(Strict):
    """Any one of them decides, except the one who asks."""

    roles: list[str] = Field(default_factory=list)
    people: list[str] = Field(default_factory=list)
    """Their user ids."""

    @model_validator(mode="after")
    def _someone(self) -> Approvers:
        if not self.roles and not self.people:
            raise ValueError("name at least one role or person who may approve")
        return self


class DoneRecord(Strict):
    """What is written down when an approved request was carried out (an order number)."""

    label: str = "Reference"
    required: bool = True


class OutcomeRule(Strict):
    """How code finds out whether a request worked: one figure, for each line or for the whole of it, read when it was
    sent and carried out, and again so many days later."""

    tool: str
    """A data tool of one of the agents. It is called as the one who asked, by code."""
    args: dict[str, Any] = Field(default_factory=dict)
    """Its arguments. `"{branch}"` is that field of the line or the request."""
    rows: str | None = None
    """Where the list is in what it gives (`rows`); None: `figure` is no list's."""
    match: dict[str, str] = Field(default_factory=dict)
    """With `rows`: which row, by column and the field that has its value (`{title: title}`)."""
    figure: str
    """The column, or without `rows` where the figure is in what the tool gives."""
    label: str
    """The figure in words."""
    better: Literal["lower", "higher"]
    after_days: int = Field(ge=1)
    """Days after it was carried out."""
    moved_by: float = Field(default=0.0, ge=0)
    """The share of itself that it must have moved by to count: 0.05 for five percent."""
    absent: float | None = None
    """What it is when its row is gone from a list that is whole (0 for a list of what is open); None: not known."""

    @model_validator(mode="after")
    def _one_row(self) -> OutcomeRule:
        if (self.rows is None) != (not self.match):
            raise ValueError("rows and match go together: which list, and which of its rows")
        if self.absent is not None and self.rows is None:
            raise ValueError("absent is about a row: it needs rows and match")
        return self

    @staticmethod
    def is_field(value: Any) -> bool:
        return isinstance(value, str) and re.fullmatch(r"\{\w+\}", value) is not None and value != "{today}"

    def names(self) -> set[str]:
        """The fields of the request it needs."""
        return {*self.match.values(), *(v[1:-1] for v in self.args.values() if self.is_field(v))}


class RequestKind(Strict):
    label: str
    about: str = ""
    """When to draft one: the agent reads it."""
    fields: dict[str, RequestField] = Field(default_factory=dict)
    lines: dict[str, RequestField] = Field(default_factory=dict)
    """What each line of its list holds; none: it has no list."""
    approvers: Approvers
    record: DoneRecord = Field(default_factory=DoneRecord)
    max_lines: int = Field(default=500, ge=1)
    remind_after_days: int | None = Field(default=None, ge=0)
    """Days without a decision until who can decide is reminded, where the project has `notices.remind`; 0: never;
    None: as that says."""
    outcome: OutcomeRule | None = None
    """How to find out whether it worked; None: nobody looks back."""
    whole: bool = False
    """Its list goes as a whole: no line can be left out."""

    def label_of(self, name: str) -> str:
        field = self.lines.get(name) or self.fields.get(name)
        return (field.label if field else None) or name.replace("_", " ").capitalize()


class RequestKinds(Strict):
    kinds: dict[str, RequestKind] = Field(default_factory=dict)
