"""Kinds of artifact. Each one has a spec, which a model writes and code checks, and a `make` that turns it into files.
The model never writes a file, a figure or a row: figures are references, rows come from held lists.

A kind of your own does the same: subclass `ArtifactKind`, and name it under `artifacts.kinds` or register it in a
plug-in with `ARTIFACT_KINDS.register("name", MyKind)`."""

from __future__ import annotations

import importlib
import mimetypes
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel, Field

from keystone.artifacts.config import ArtifactsConfig
from keystone.artifacts.material import Material
from keystone.core.errors import ConfigError, KeystoneError
from keystone.core.plugins import Registry, import_object, registry
from keystone.core.strict import Strict
from keystone.verify.figures import typed_in
from keystone.verify.protocols import CheckContext, Grading, Issue, check
from keystone.verify.schemas import Claim


class ArtifactError(KeystoneError):
    code = "artifacts.refused"


@dataclass(frozen=True)
class File:
    name: str
    data: bytes

    @property
    def media_type(self) -> str:
        return mimetypes.guess_type(self.name)[0] or "application/octet-stream"


@dataclass
class Made:
    """What a kind made. `record` is what code measured of it (pages, rows, sheets): the answer quotes that."""

    title: str
    files: list[File]
    record: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] | None = None
    """What a client can draw itself instead of showing the file."""
    notes: list[str] = field(default_factory=list)


class ArtifactSpec(Strict):
    """What the model writes for a kind. `problems` says what is wrong beyond its shape and its references."""

    def problems(self, material: Material) -> Iterable[tuple[str, str]]:
        """Each problem as (place, what is wrong and what to do). What `material` raises counts as one too."""
        return ()


class NotedSpec(ArtifactSpec):
    """A spec with notes below what is made. A picture has no more words than these, its title and its labels."""

    caveats: list[str] = Field(default_factory=list, description="what a reader must know about the data")


class WordedSpec(NotedSpec):
    """A spec with words of the model's own: what they compare is stated for code to check."""

    claims: list[Claim] = Field(default_factory=list, description="Comparisons the words make, stated as structure")


def file_name(title: str, ending: str, number: int | None = None) -> str:
    """A file name from a title: its words, no marks a file system or a shell would read. `number`: which of several
    with this title."""
    words = re.sub(r"[^\w]+", "-", title).strip("-_").lower()[:60].strip("-_")
    return f"{words or 'file'}{'' if number is None else f'-{number}'}.{ending}"


class ArtifactKind:
    name: str
    about: str
    """For the agent that asks for one: what it is good for."""
    guide: ClassVar[str] = ""
    """For the model that writes the spec: how to do it well."""
    spec: ClassVar[type[ArtifactSpec] | None] = None
    """None: no model is needed; `make` gets the sources alone."""
    opt_in: ClassVar[bool] = False
    """Whether agents may make it only where the project names it under `artifacts.kinds`."""

    in_chat: ClassVar[bool] = False
    """Whether it stands in the chat among the words, as a picture does; the rest opens beside it."""

    from_data: ClassVar[bool] = True
    """Whether it is made from held results, so that one asked for without any is sent back."""

    def make(self, spec: Any, material: Material) -> Made:
        """Files from a checked spec. Runs on a thread of its own, one at a time."""
        raise NotImplementedError

    async def tried(self, spec: Any, material: Material) -> Grading:
        """What goes wrong when what is made is used, once the checks have nothing against its spec: `unmet` goes back
        to the writer, `open` with the file as a note."""
        return Grading()

    async def finished(self, made: Made, spec: Any, material: Material) -> Made:
        """What `make` gave, with the files that something outside this process makes of it."""
        return made


ARTIFACT_KINDS: Registry[type[ArtifactKind]] = registry("artifact kinds")


def checked_with(spec: ArtifactSpec, ctx: CheckContext) -> Material:
    """What a draft is checked with: all that its writer holds."""
    return Material(ctx.results, ctx.display, ctx.pack.labels if ctx.pack else None,
                    typed=lambda text: typed_in(text, ctx.held(spec)), asked=ctx.asked)


@check("artifact", "report")
def fits(obj: BaseModel, ctx: CheckContext) -> list[Issue]:
    """What a kind says is wrong with its spec."""
    if not isinstance(obj, ArtifactSpec):
        return []
    try:
        return [Issue("artifact", place, why) for place, why in obj.problems(checked_with(obj, ctx))]
    except KeystoneError as exc:  # what `material` refuses, such as a column the list does not have
        return [Issue("artifact", "", exc.advice)]


def kinds_of(config: ArtifactsConfig) -> dict[str, ArtifactKind]:
    """The kinds agents may make, by name: the built-in and registered ones, and the project's own."""
    for module in ("apps", "designs", "pictures", "reports", "sketches", "slides", "tables"):
        importlib.import_module(f"keystone.artifacts.{module}")
    ours = {name: ARTIFACT_KINDS.get(name) for name in ARTIFACT_KINDS.names()}
    found = {name: kind() for name, kind in ours.items() if not kind.opt_in}
    for name, settings in config.kinds.items():
        if not settings.import_ and name not in ours:
            raise ConfigError(f"artifacts.kinds.{name}: there is no such kind",
                              fix=f"known: {', '.join(sorted(ours))}; or give its `import`")
        kind: Any = import_object(settings.import_) if settings.import_ else ours[name]
        found[name] = kind(**settings.config)
        if not isinstance(found[name], ArtifactKind):
            raise ConfigError(f"artifacts.kinds.{name}: {settings.import_} is no ArtifactKind")
        if settings.description:
            found[name].about = settings.description
        if not settings.enabled:
            found.pop(name)
    return found
