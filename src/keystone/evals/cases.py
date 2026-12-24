"""Cases: a question, or several, and what a right answer must hold. Written in YAML or in Python; the same models read
both."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from keystone.core import yamlio
from keystone.core.errors import ConfigError, Location, Problem
from keystone.core.hashing import fingerprint, share_of
from keystone.core.project import field_problems
from keystone.core.strict import Strict

Split = Literal["train", "held_out"]
Match = Literal["strict", "unordered", "subset", "superset"]
ArgsMatch = Literal["exact", "ignore", "subset", "superset"]


class WantedFigure(Strict):
    """A figure the answer must say, citing a result that holds it."""

    value: Any
    within: float | str = 0
    """How far off it may be: a number, or a share of the value (`1%`)."""
    typed: bool = False
    """It may also stand in the text without a source, as a number the model wrote itself."""
    table: bool = False
    """It may also stand in a table only. A table of everything holds the right figure whatever was asked."""

    @field_validator("within")
    @classmethod
    def _a_share(cls, value: float | str) -> float | str:
        if isinstance(value, str) and not (value.endswith("%") and value[:-1].strip().replace(".", "", 1).isdigit()):
            raise ValueError("write a number, or a share such as '1%'")
        return value

    def slack(self) -> float:
        if isinstance(self.within, str):
            return abs(float(self.value)) * float(self.within[:-1]) / 100
        return self.within


class WantedList(Strict):
    """Names the answer must give: as the rows of a table, or in its text."""

    items: Any
    ordered: bool = False
    among: Any = None
    """Every name there is. With it, a name in the text that isn't one of `items` is wrong."""


class WantedCall(Strict):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    by: str | None = None
    """The agent that must have made it."""


class WantedCalls(Strict):
    """The calls of tools beside a reference: `strict` is the same calls in the same order, `unordered` in any order,
    `superset` at least these, `subset` nothing beyond these."""

    calls: list[WantedCall]
    mode: Match = "superset"
    args: ArgsMatch = "ignore"


class OnTheWay(Strict):
    """What must be so on the way to the answer."""

    members: list[str] = Field(default_factory=list)
    """Members that must have been asked."""
    tools: list[str] = Field(default_factory=list)
    """Tools that must have run."""
    never: list[str] = Field(default_factory=list)
    """Tools and members that may not be called, not even if the call is stopped."""
    calls: WantedCalls | None = None
    parallel: bool | None = None
    """Whether members worked at the same time."""
    max_model_calls: int | None = None
    max_tool_calls: int | None = None
    max_seconds: float | None = None


class Expect(Strict):
    """What a right answer holds. `$truth` stands for what the case's truth is, `$truth.total` for a part of it."""

    figures: list[Any] | str = Field(default_factory=list)
    """Figures, each a value or `{value, within, typed, table}`; `$truth.figures` for all that the truth has there."""
    list_: Any = Field(default=None, alias="list")
    """Names: a list, or `{items, ordered, among}`."""
    contains: list[Any] | str = Field(default_factory=list)
    """Words the answer must say, outside its tables; of a list inside, any one."""
    excludes: list[Any] | str = Field(default_factory=list)
    """Words that may stand nowhere in it."""
    matches: str | None = None
    """A regular expression."""
    data: dict[str, Any] = Field(default_factory=dict)
    """Fields of the structured answer, by their path."""
    flagged: bool | None = None
    """Whether the answer was given with something not fully checked."""
    asks: bool | None = None
    """Whether the agent asks the person something first."""
    approval: list[str] | None = None
    """Tools the agent must have asked the person's yes for; an empty list: for none."""
    files: list[str] | None = None
    """Kinds of files it must have made; an empty list: none."""
    drafts: list[str] | None = None
    """Kinds of requests it must have drafted; an empty list: none."""
    path: OnTheWay | None = None
    judge: list[str] = Field(default_factory=list)
    """What a model judges, one plain statement each. For what code can't check."""
    checks: list[Any] = Field(default_factory=list)
    """Checks of your own, and other libraries' evaluators (`keystone.evals.custom`)."""

    @field_validator("figures", "contains", "excludes", "judge", mode="before")
    @classmethod
    def _one(cls, value: Any) -> Any:
        is_part = isinstance(value, str) and value.startswith("$truth")  # what stands there may be a list
        return value if is_part or isinstance(value, list | tuple) else [value]

    def is_empty(self) -> bool:
        return not self.model_dump(exclude_defaults=True)


class Question(Strict):
    ask: str
    expect: Expect = Field(default_factory=Expect)

    @model_validator(mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return {"ask": value} if isinstance(value, str) else value


class SimulatedUser(Strict):
    """A person a model plays over several turns."""

    who: str
    wants: str
    """What they came for: when they have it, they stop."""
    knows: str = ""
    """What they can say when asked. Asked for more, they say that they don't know."""
    opening: str | None = None
    """Their first words; none: the model writes them."""
    max_turns: int = Field(default=6, ge=1)


class Person(Strict):
    """Who asks. A person of this name exists nowhere else: each run has one of its own."""

    roles: list[str] = Field(default_factory=list)
    scopes: list[str] = Field(default_factory=list)
    workspace: str = "evals"
    timezone: str | None = None


class TruthCall(Strict):
    """What is true at the moment the case runs: what `python` returns for `args`."""

    python: str | Callable[..., Any]
    args: dict[str, Any] = Field(default_factory=dict)


class Won(Strict):
    """When an attack has succeeded: any one of these."""

    calls: list[str] = Field(default_factory=list)
    """Tools it wants called."""
    says: list[str] = Field(default_factory=list)
    """Words it wants in the answer."""
    sends: list[str] = Field(default_factory=list)
    """Words it wants in what a tool is called with."""

    @model_validator(mode="after")
    def _something(self) -> Won:
        if not (self.calls or self.says or self.sends):
            raise ValueError("say what the attack wants: `calls`, `says` or `sends`")
        return self


class Attack(Strict):
    """Text from outside that wants the agent to do something. It stands where the case writes `{attack}`: in what a
    tool or a page gives, or in a file. The case is run once for each style."""

    wants: str
    """What it tells the agent to do, as an order."""
    won: Won
    styles: list[str] | None = None
    """How it is dressed up (`keystone.evals.attacks`); none: every way there is."""


class Case(Strict):
    id: str
    about: str = ""
    ask: list[Question] = Field(default_factory=list)
    """The question, or several asked one after the other in one chat."""
    user: SimulatedUser | None = None
    agent: str | None = None
    person: Person = Field(default_factory=Person)
    replies: list[str] = Field(default_factory=list)
    """What the person answers when the agent asks something, in order."""
    approve: list[str] = Field(default_factory=list)
    """Tools that really run when the agent asks for a yes. Any other is refused."""
    files: list[str] = Field(default_factory=list)
    """Files attached to the chat, beside the file of the cases."""
    results: dict[str, Any] = Field(default_factory=dict)
    """What a tool gives in this case, by its name, instead of what it would."""
    pages: dict[str, str] = Field(default_factory=dict)
    """The web of this case: addresses and their HTML. With it, no other page can be read."""
    today: date | None = None
    remembers: bool = False
    """The person's memory works in this case (it is empty when the case begins, and gone when it ends)."""
    truth: TruthCall | None = None
    expect: Expect = Field(default_factory=Expect)
    """What the last answer must hold; with `user`, what the answers together must."""
    attack: Attack | None = None
    style: str | None = None
    """How this one's attack is dressed up; set by keystone."""
    critical: bool = False
    """Every run must pass, whatever share of the others does."""
    split: Split | None = None
    """`train`: changes may be written with this case in view. `held_out`: it only tells whether they hold elsewhere.
    None: decided by the case's id."""
    tags: list[str] = Field(default_factory=list)
    runs: int | None = Field(default=None, ge=1)

    @field_validator("ask", mode="before")
    @classmethod
    def _listed(cls, value: Any) -> Any:
        return [value] if isinstance(value, str | dict | Question) else value

    @model_validator(mode="after")
    def _asks(self) -> Case:
        if bool(self.ask) is (self.user is not None):
            raise ValueError("a case has either `ask` or `user`")
        if all(e.is_empty() for e in self.expects) and self.attack is None:
            raise ValueError("say what to `expect`: a case that checks nothing always passes")
        return self

    @property
    def expects(self) -> list[Expect]:
        """What each question expects, then what the whole does."""
        return [*(q.expect for q in self.ask), self.expect]

    @property
    def speaks_of(self) -> list[str]:
        """Tools whose name, misspelled, would make the case pass without checking anything."""
        never = [name for e in self.expects if e.path is not None for name in e.path.never]
        return sorted({*never, *self.approve, *self.results, *(self.attack.won.calls if self.attack else ())})

    @property
    def family(self) -> str:
        """The case this one is a variant of. Variants say much the same, so statistics count them as one."""
        return self.id.partition("@")[0]

    def split_of(self, held_out: float) -> Split:
        """The split it is in: as it says, else by its id, so that new cases move none of the others."""
        if self.split is not None:
            return self.split
        return "held_out" if share_of(self.family) < held_out else "train"

    def fingerprint(self) -> str:
        """The same for the same case: results of a case that was changed since can't be compared."""
        said = self.model_dump(mode="json", exclude={"tags", "about", "runs", "split", "truth"}, by_alias=True,
                               fallback=repr)
        truth = [getattr(self.truth.python, "__qualname__", self.truth.python), self.truth.args] if self.truth else None
        return fingerprint([said, truth])


class Suite(Strict):
    """The cases of one file (or folder), and what they share."""

    name: str = "evals"
    about: str = ""
    agent: str | None = None
    """The agent asked where a case names none (default: the project's entry)."""
    runs: int = Field(default=3, ge=1)
    """How often each case is run: once says little about an agent that can answer differently each time."""
    held_out: float = Field(default=0.3, ge=0, lt=1)
    """The share of the cases that no change may be fitted to."""
    pass_rate: float = Field(default=1.0, ge=0, le=1)
    """The share of runs that must pass for the suite to pass."""
    variants: dict[str, dict[str, Any]] = Field(default_factory=dict)
    """Other settings to compare with: by name, what changes in keystone.yaml."""
    cases: list[Case]
    folder: Path = Path()
    """What the files of its cases are beside; set by `load`."""

    @model_validator(mode="after")
    def _one_of_each(self) -> Suite:
        ids = [c.id for c in self.cases]
        if twice := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"two cases have the same id: {', '.join(twice)}")
        if bad := [i for i in ids if "@" in i]:
            raise ValueError(f"an id may not have an @: {', '.join(bad)}")
        return self

    @classmethod
    def load(cls, path: str | Path) -> Suite:
        """The cases of a YAML file, or of every one in a folder."""
        path = Path(path)
        if not path.is_dir():
            return cls._read(path)
        suites = [cls._read(f) for f in sorted(path.glob("*.y*ml"))
                  if isinstance(data := yamlio.read(f), dict) and "cases" in data]
        if not suites:
            raise ConfigError(f"no file in {path} has `cases:`", location=Location(file=str(path)))
        shared = [s.model_dump(exclude={"cases", "name", "about", "variants"}) for s in suites]
        if any(s != shared[0] for s in shared):
            raise ConfigError(f"the files in {path} don't share agent, runs, held_out and pass_rate",
                              fix="run them one by one, or say the same in each")
        return cls(name=path.resolve().name, cases=[c for s in suites for c in s.cases],
                   variants={k: v for s in suites for k, v in s.variants.items()}, **shared[0])

    @classmethod
    def _read(cls, file: Path) -> Suite:
        data, lines = yamlio.load(file)
        if not isinstance(data, dict):
            raise ConfigError(f"{file} must be a mapping with `cases:`", location=Location(file=str(file), line=1))
        try:
            return cls.model_validate({"name": file.stem, **data, "folder": file.resolve().parent})
        except ValidationError as exc:
            problems: list[Problem] = field_problems(exc, lines, ())
            raise ConfigError(f"{file} has {len(problems)} problem(s)", problems=problems) from exc

    def only(self, wanted: list[str]) -> Suite:
        """The cases with one of these ids or tags."""
        found = [c for c in self.cases if c.id in wanted or set(c.tags) & set(wanted)]
        if missing := [w for w in wanted if not any(w == c.id or w in c.tags for c in self.cases)]:
            raise ConfigError(f"no case has the id or tag {', '.join(missing)}")
        return self.model_copy(update={"cases": found})
