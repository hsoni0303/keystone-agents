"""The structured objects agents end with: a worker's `Report` (or `HandOff`), an orchestrator's `Answer`. Text fields
cite figures by reference (`{sales1.p1.total}`); code renders them. Packs and agents may extend both."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from functools import lru_cache
from typing import Annotated, Any, ClassVar, Literal, get_args, get_origin

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, create_model, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from keystone.core.ids import is_id_segment
from keystone.core.plugins import import_object
from keystone.core.references import BRACED, bare, braced, find_all, strings
from keystone.core.specparts import OWN_ANSWER, AnswerPart, AnswerSettings, ReportSettings
from keystone.core.strict import Strict

SHARE = "share_"
Relation = Literal["highest", "lowest", "more", "less", "same", "share_all", "share_nearly_all", "share_most",
                   "share_about_half", "share_a_minority", "share_few", "share_none", "count", "part_of",
                   "same_thing", "rising", "falling", "did"]


def is_reference(text: str) -> bool:
    """Whether a text has the form of a reference, with its braces or without: it opens with an id."""
    return is_id_segment(re.split(r"[.\[]", bare(text), maxsplit=1)[0])


def _braced(text: str) -> str:
    """A reference in braces, also when it came without: `p1.total` -> `{p1.total}`."""
    return braced(text) if is_reference(text) else text


def _each(refs: Any) -> Any:
    """One reference to an item: "{p1.part} / {p1.total}" names two."""
    if not isinstance(refs, list):
        return refs
    found = [BRACED.findall(ref) if isinstance(ref, str) else [] for ref in refs]
    return [one for ref, several in zip(refs, found, strict=True)
            for one in ([f"{{{r}}}" for r in several] if len(several) > 1 else [ref])]


def _not_zero(ref: Any) -> Any:
    """A figure to compare with, None for zero."""
    return None if bare(str(ref)).lower() in ("", "0", "0.0", "zero", "none") else ref


CAVEATS = "What changes how a figure here may be read or used, each once: that you worked it out in a way another " \
          "person might not have, that part of the data is missing. Nothing else: not what the tools can't do, and " \
          "not what nobody asked about"
"""What the form says of `caveats`: a model fills in whatever a form offers."""


class NotShown:
    """Marks a field whose words code reads and no reader sees: a digit in it is no figure somebody typed."""


class IsCode(NotShown):
    """Marks a field that holds program text: what stands in braces there is no reference."""


Code = Annotated[str, IsCode()]
"""Program text, such as the script of a page."""
Name = Annotated[str, NotShown()]
"""The name of a column, a member or another thing code looks up."""
Ref = Annotated[str, AfterValidator(_braced), NotShown()]
"""A reference to what is held, such as a figure or a list."""
Refs = Annotated[list[Ref], BeforeValidator(_each)]
OrZero = Annotated[Ref | None, BeforeValidator(_not_zero)]


class Figure(Strict):
    ref: Ref = Field(description="A reference to a held figure, in braces: {p1.total}")
    label: str = Field(description="What the figure is, in words, without the number")


class Claim(Strict):
    """One claim your words make beyond the figures themselves, stated so that code can check it. A sentence that only
    gives a figure makes none."""

    says: str = Field("", description="the words that make the claim")
    relation: Relation = Field(description=(
        "highest, lowest: the figures are the most or the least of their column (best, leads, the top three). "
        "more, less: the first figure against the second (rose, behind; later, earlier). "
        "same: two or more that are about the same. "
        "rising, falling: every step from the first figure to the last goes that way. "
        "share_...: a share said in a word: all, nearly_all (from 90%), most (over 50%), about_half, a_minority, few "
        "(to 10%), none; of a whole, or of a list's rows ('most branches are open late'). "
        "count: how many of a list's rows are so ('the only two', '7 of the 20'). "
        "part_of: a part and its whole, both given ('six of the eleven'). "
        "same_thing: figures given as one thing's, from more than one place. "
        "did: something was done for the person"))
    figures: Refs = Field(default_factory=list, description=(
        "the figures it rests on. highest, lowest, rising, falling: cells of one column, {q1.rows[0].price}. share: "
        "one in %, or the part and its whole. count: the number the words say. same_thing: what names "
        "the thing, then its figures. did: the record, {art1}"))
    in_order: bool = Field(False, description="highest, lowest: the words also rank the figures in the order given")
    among: Refs = Field(default_factory=list, description="highest, lowest: more lists the ranking covers")
    excluding: Refs = Field(default_factory=list, description="highest, lowest: rows the words leave out")
    rows: Ref | None = Field(None, description="share, count: the list's column it is about, {q1.rows.price}")
    rows_are: Literal["more", "less", "same"] | None = Field(None, description=(
        "share, count: how each counted row compares with `than`"))
    than: OrZero = Field(None, description=(
        "share, count: what each is compared with, a figure, a limit (2) or, for `same`, a word of the "
        "column (Studio); left out: zero"))


class OpenQuestion(Strict):
    question: str
    options: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _only_the_question(cls, value: Any) -> Any:
        return {"question": value} if isinstance(value, str) else value


class TableRef(Strict):
    ref: Ref = Field(description="A held list, e.g. {q1.rows}; rows are filled in by code")
    title: str | None = None
    columns: list[Name] | None = Field(default=None, description="the list's own columns to show, in order")
    in_chat: bool = Field(default=False, description=(
        "true: it is the answer itself, since the list or table was asked for: it stands in the chat, one at most. "
        "Left out: it backs the words up, and stands beside the chat when there are several"))


class Report(Strict):
    """A worker's report to its orchestrator."""

    findings: list[str] = Field(description="What was found, each statement citing references in braces")
    figures: list[Figure] = Field(default_factory=list, description="The key figures, by reference")
    tables: list[TableRef] = Field(default_factory=list, description="Whole lists the request asks for, by reference")
    caveats: list[str] = Field(default_factory=list, description=CAVEATS)
    open_questions: list[OpenQuestion] = Field(default_factory=list, description="Questions for the person")
    assumptions: list[str] = Field(default_factory=list, description="Readings you chose where the ask was open")
    not_mine: list[str] = Field(default_factory=list, description="Parts of the request that another member has the "
                                                                  "data for: each part and the member's name")
    claims: list[Claim] = Field(default_factory=list, description="Comparisons, stated as structure")

    @field_validator("open_questions", mode="before")
    @classmethod
    def _one_question(cls, value: Any) -> Any:
        return [value] if isinstance(value, str) else value


class Handed(Strict):
    """What a piece of a phase hands in: the phase's fields, which are added to it, and nothing that nobody reads."""

    caveats: list[str] = Field(default_factory=list, description=CAVEATS)


class HandOff(Strict):
    """Nothing of the request is this worker's: which member owns it."""

    to: Name = Field(description="The member whose work it is, by name")
    reason: str


class Section(Strict):
    heading: str
    text: str


def _loose(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def column_keys(columns: list[str], rows: list[dict[str, Any]]) -> tuple[dict[str, str], list[str]]:
    """Each asked column's row key, matched loosely ("Order count" finds `order_count`), and the columns that match
    no key at all."""
    keys = list(dict.fromkeys(k for r in rows for k in r))
    loose = {_loose(k): k for k in keys}
    found: dict[str, str] = {}
    unknown: list[str] = []
    for col in columns:
        key = col if col in keys else loose.get(_loose(col))
        if key is None:
            unknown.append(col)
        else:
            found[col] = key
    return found, unknown


class Answer(Strict):
    """An orchestrator's answer to the person."""

    summary: str = Field(description="The answer in a few sentences, in short paragraphs, figures as references "
                                     "in braces")
    points: list[str] = Field(default_factory=list)
    sections: list[Section] = Field(default_factory=list)
    key_figures: list[Figure] = Field(default_factory=list, description="The figures that answer the question, six at "
                                                                        "most")
    compared: list[list[str]] = Field(default_factory=list, description=(
        "A small table you write yourself, whenever a table is asked for or things are compared in more than one "
        "respect, and no held list is that table: the first row names the columns, then a row for each respect, in a "
        "few words a cell, figures as references. The summary does not go through it again"))
    tables: list[TableRef] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list, description="Comparisons, stated as structure")
    caveats: list[str] = Field(default_factory=list, description=CAVEATS)
    next_steps: list[str] = Field(default_factory=list)
    artifacts: list[str] = Field(default_factory=list, description=(
        "Files to hand over, e.g. {art1}. Left out: every one made for this question"))
    scope: list[str] = Field(default_factory=list, description="The population and assumptions the answer covers")
    not_covered: list[str] = Field(default_factory=list, description=(
        "What was asked and could not be answered, and why. Not what else could have been looked at"))


def _not_shown(annotation: Any) -> bool:
    """Whether a field's type says that no reader sees its words: a choice from a set, a name or a reference, alone, in
    a list or left out."""
    if get_origin(annotation) is Literal:
        return True
    if get_origin(annotation) is Annotated:
        held, *marks = get_args(annotation)
        return any(isinstance(m, NotShown) for m in marks) or _not_shown(held)
    inner = [a for a in get_args(annotation) if a is not type(None)]
    return bool(inner) and all(_not_shown(a) for a in inner)


@lru_cache(maxsize=1024)
def not_text(schema: type[BaseModel]) -> frozenset[str]:
    """The fields of a schema that are no text for a reader."""
    if issubclass(schema, Claim):
        return frozenset(schema.model_fields)
    return frozenset(name for name, field in schema.model_fields.items()
                     if any(isinstance(m, NotShown) for m in field.metadata) or _not_shown(field.annotation))


def code_in(schema: type[BaseModel]) -> frozenset[str]:
    """The fields of a schema that hold program text."""
    return frozenset(name for name, field in schema.model_fields.items()
                     if any(isinstance(m, IsCode) for m in field.metadata))


def with_texts(obj: Any, change: Callable[[str], str]) -> Any:
    """`obj` as plain data, with `change` made to every text a reader is shown."""
    if isinstance(obj, BaseModel):
        skipped = not_text(type(obj))
        return {name: value if name in skipped else with_texts(getattr(obj, name, value), change)
                for name, value in obj.model_dump().items()}
    if isinstance(obj, list):
        return [with_texts(item, change) for item in obj]
    if isinstance(obj, dict):
        return {k: with_texts(v, change) for k, v in obj.items()}
    return change(obj) if isinstance(obj, str) else obj


def is_blank(value: Any) -> bool:
    """Whether what was handed in holds nothing at all."""
    if isinstance(value, dict):
        return all(is_blank(v) for v in value.values())
    if isinstance(value, list):
        return all(is_blank(v) for v in value)
    return value is None or (isinstance(value, str) and not value.strip())


def text_parts(obj: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Every piece of model-written text in an answer or report, with its path."""
    if isinstance(obj, BaseModel):
        for name in type(obj).model_fields:
            if name in not_text(type(obj)):
                continue
            yield from text_parts(getattr(obj, name), f"{path}.{name}" if path else name)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            yield from text_parts(item, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def references_in(obj: BaseModel) -> list[str]:
    """Every reference an answer or report cites, in text and in structured fields."""
    said = strings(obj.model_dump(exclude=set(code_in(type(obj)))))
    return list(dict.fromkeys(ref for text in said for ref in find_all(text)))


class _PartOfAnswer(Answer):
    left_out: ClassVar[tuple[str, ...]] = ()

    @model_validator(mode="before")
    @classmethod
    def _only_its_parts(cls, value: Any) -> Any:
        if filled := [name for name in cls.left_out if isinstance(value, dict) and value.get(name)]:
            raise ValueError(f"this answer has no {', '.join(filled)}: say what matters of it in the summary, and "
                             "leave the rest out")
        return value


@lru_cache(maxsize=64)
def _answer_with(parts: frozenset[str]) -> type[Answer]:
    """`Answer` as a form without its other optional parts: the model isn't shown them, and can't fill them in."""
    left_out = tuple(name for name in get_args(AnswerPart) if name not in parts)
    unseen: Any = SkipJsonSchema
    fields: dict[str, Any] = {name: (unseen[Answer.model_fields[name].annotation], Field(default_factory=list))
                              for name in left_out}
    made: type[_PartOfAnswer] = create_model("Answer", __base__=_PartOfAnswer, **fields)
    made.left_out = left_out
    return made


def schema_of(ends: AnswerSettings | ReportSettings) -> type[BaseModel] | None:
    """The model an agent ends with; None for keystone's own as it is."""
    ref = ends.schema_
    if ref is None or ref in (OWN_ANSWER, "keystone.Report"):
        parts = getattr(ends, "parts", None)
        return None if parts is None else _answer_with(frozenset(parts))
    made: type[BaseModel] = import_object(ref) if isinstance(ref, str) else ref
    return made
