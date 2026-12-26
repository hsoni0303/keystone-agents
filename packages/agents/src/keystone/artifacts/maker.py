"""Making an artifact: a writer drafts the kind's spec from held results, code makes the files, and the result is held
as `art1` with what was measured of them."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from keystone.artifacts.config import ArtifactsConfig
from keystone.artifacts.kinds import ArtifactError, ArtifactKind, ArtifactSpec, File, Made, checked_with, kinds_of
from keystone.artifacts.material import Material
from keystone.artifacts.store import ArtifactStore
from keystone.artifacts.trying import Browser
from keystone.core.holding import hold
from keystone.core.plugins import ImplSpec, build_impl
from keystone.core.references import find_result
from keystone.core.results import Result
from keystone.core.run import RunContext
from keystone.verify.protocols import CheckContext, Grading
from keystone.verify.render import qualify_data
from keystone.verify.schemas import code_in

DRAWING = threading.Lock()
"""Held while files are drawn: ReportLab's fonts and PDFium are not made for several threads."""
NOT_LEFT = ("shape", "references", "artifact")
"""Checks whose problems keep a file from being made. What the others still say goes with it as a note."""


@dataclass(frozen=True)
class Order:
    """What a writer is asked for. References are the caller's."""

    kind: ArtifactKind
    brief: str
    sources: Sequence[str]
    title: str | None = None
    before: Mapping[str, Any] | None = None
    """The spec of the version to change."""
    beside: Sequence[str] = ()
    """What else is being made at the same time."""


@dataclass(frozen=True)
class Draft:
    """What a writer hands back: its final record, and the context whose results its references name."""

    final: Mapping[str, Any]
    ctx: RunContext


Writer = Callable[[RunContext, Order], Awaitable[Draft]]


class Artifacts:
    """The artifacts of every chat: the kinds, where files are kept, and who writes the specs. `write` is set by the
    layer that runs agents; put your own function there to have something else write them."""

    def __init__(self, config: ArtifactsConfig | None = None, root: Path | None = None) -> None:
        self.config = config or ArtifactsConfig()
        self.root = root or Path.cwd()
        self.store = ArtifactStore(self.config, self.root)
        self.write: Writer | None = None
        browser = self.config.browser
        self.browser: Browser | None = build_impl(browser) if isinstance(browser, ImplSpec) else None
        """Where pages are tried. For `docker` it is set by the layer that has the image."""

    @cached_property
    def kinds(self) -> dict[str, ArtifactKind]:
        return kinds_of(self.config)

    def kind(self, name: str) -> ArtifactKind:
        if name not in self.kinds:
            raise ArtifactError(f"there is no kind '{name}'", fix=f"there are: {', '.join(self.kinds)}")
        return self.kinds[name]

    async def make(self, ctx: RunContext, order: Order, *, revises: Result | None = None) -> Result:
        """Have the artifact made and held for `ctx`. Raises why it could not be."""
        ctx.emit("artifact.started", kind=order.kind.name, title=order.title or "")
        if order.kind.spec is None:
            made = await self._drawn(order.kind, None, self._material(ctx, order))
            return self.keep(ctx, made, order.kind.name, sources=order.sources, revises=revises)
        if self.write is None:
            raise ArtifactError("nothing is set up here to write artifacts")
        draft = await self.write(ctx, order)
        spec = accepted(order.kind.spec, draft.final)
        made = await self._drawn(order.kind, spec, self._material(draft.ctx, order))
        made.notes += [flag for flag in draft.final.get("flags") or [] if flag not in made.notes]
        return self.keep(ctx, made, order.kind.name, spec=spec, call=ctx.results.local(draft.ctx.frame.call_id),
                         sources=order.sources, revises=revises)

    def _material(self, ctx: RunContext, order: Order) -> Material:
        pack = ctx.pack
        config = self.config

        def path(name: str | None) -> str | None:
            return str(self.root / name) if name else None

        theme = config.theme.model_copy(update={"font": path(config.theme.font),
                                                "bold_font": path(config.theme.bold_font)})
        return Material(ctx.results, ctx.display, pack.labels if pack else None, theme=theme, browser=self.browser,
                        brand=config.brand.model_copy(update={"mark": path(config.brand.mark)}),
                        sources=list(order.sources), title=order.title or "", max_rows=config.max_rows)

    async def tried(self, ctx: RunContext, order: Order, spec: ArtifactSpec, checks: CheckContext) -> Grading:
        """A checked draft made and used: what goes wrong then, for its writer."""
        material = replace(self._material(ctx, order), typed=checked_with(spec, checks).typed)
        return await order.kind.tried(spec, material)

    @staticmethod
    async def _drawn(kind: ArtifactKind, spec: ArtifactSpec | None, material: Material) -> Made:
        def work() -> Made:
            with DRAWING:
                return kind.make(spec, material)

        return await kind.finished(await asyncio.to_thread(work), spec, material)

    async def deliver(self, ctx: RunContext, title: str, files: Mapping[str, bytes], *, kind: str = "file",
                      record: Mapping[str, Any] | None = None, sources: Sequence[str] = ()) -> Result:
        """Keep files that were made elsewhere (`deliver` says it for tools)."""
        named = [File(Path(name).name, data) for name, data in files.items()]
        return await asyncio.to_thread(self.keep, ctx, Made(title, named, dict(record or {})), kind, sources=sources)

    def keep(self, ctx: RunContext, made: Made, kind: str, *, spec: ArtifactSpec | None = None,
             call: str | None = None, sources: Sequence[str] = (), revises: Result | None = None) -> Result:
        """Keep the files for the person, and hold what they are for the run."""
        if not ctx.thread_id:
            raise ArtifactError("files are kept for a chat, and this run has none")
        about = self.store.add(ctx.thread_id, kind, made, spec.model_dump_json() if spec else "null",
                               revises=str(revises.args.get("artifact")) if revises else None,
                               in_chat=(known := self.kinds.get(kind)) is not None and known.in_chat)
        result = hold(ctx, {"title": made.title, "kind": kind, "files": [f.name for f in made.files], **made.record},
                      kind="artifact", source="make_artifact", caveats=made.notes, derived_from=sources,
                      units=_counts(made.record),
                      args={"artifact": about.id, "run": ctx.run_id, "sources": list(sources),
                            **({"call": call} if call else {}), **({"revises": revises.id} if revises else {})})
        ctx.emit("artifact.made", artifact=about.model_dump(mode="json", exclude={"data"}))
        return result

    def spec_of(self, ctx: RunContext, result: Result) -> dict[str, Any] | None:
        """The spec an artifact was made from, its references as `ctx` holds them; None when no spec made it."""
        spec = json.loads(self.store.spec(ctx.thread_id or "", str(result.args["artifact"])))
        if not isinstance(spec, dict):
            return None
        call = as_held(result, str(result.args.get("call") or "")).strip(".")
        code = self.code_of(result)
        return {name: value if name in code else qualify_data(value, call) for name, value in spec.items()}

    def code_of(self, result: Result) -> frozenset[str]:
        """The fields of an artifact's spec that hold program text."""
        kind = self.kinds.get(result.value["kind"])
        return code_in(kind.spec) if kind is not None and kind.spec is not None else frozenset()

    def handed_over(self, ctx: RunContext, named: Sequence[str] = ()) -> list[dict[str, Any]]:
        """The artifacts an answer goes out with: those it names, or every one made in this run that no later one
        replaced. One the person removed meanwhile is left out."""
        held = ctx.results.all("artifact")
        if named:
            wanted = {found[0].id for ref in named if (found := find_result(ref, ctx.results)) is not None}
        else:
            this_run = [r for r in held if r.args.get("run") == ctx.run_id]
            wanted = {r.id for r in this_run} - {as_held(r, str(r.args.get("revises") or "")) for r in this_run}
        kept = {a.id: a for a in self.store.list(ctx.thread_id or "")}
        return [{"ref": r.id, **kept[a].model_dump(mode="json")} for r in held
                if r.id in wanted and (a := str(r.args["artifact"])) in kept]


def as_held(result: Result, ref: str) -> str:
    """An id in a result's arguments as the one who holds the result names it."""
    call = result.id.rpartition(".")[0]
    return f"{call}.{ref}" if call else ref


def _counts(record: Mapping[str, Any]) -> dict[str, str]:
    units: dict[str, str] = {}
    for name, value in record.items():
        if isinstance(value, int):
            units[name] = "count"
        elif isinstance(value, list):
            units |= {f"{name}.{k}": "count" for row in value if isinstance(row, dict) for k, v in row.items()
                      if isinstance(v, int)}
    return units


def accepted(schema: type[ArtifactSpec], final: Mapping[str, Any]) -> ArtifactSpec:
    """The spec a writer handed in, when a file can be made from it."""
    try:
        spec = schema.model_validate(final.get("object") or {})
    except ValidationError:
        raise ArtifactError("the writer ended without a draft", fix="say in `brief` what it is to show") from None
    left = [flag for flag in final.get("flags") or [] if flag.split(":", 1)[0] in NOT_LEFT]
    if left:
        raise ArtifactError("no draft could be made to fit: " + "; ".join(left[:6]),
                            fix="ask for something the sources can show")
    return spec


async def deliver(ctx: RunContext, title: str, files: Mapping[str, bytes], *, kind: str = "file",
                  record: Mapping[str, Any] | None = None, sources: Sequence[str] = ()) -> Result:
    """Hand over files a tool of your own made: kept with the chat's artifacts, held as `art1`, and listed with the
    answer. A tool returns `view_of(ctx, await deliver(ctx, "Seating plan", {"plan.pdf": data}))`."""
    service: Artifacts | None = ctx.service("artifacts")
    if service is None:
        raise ArtifactError("no artifacts are kept here")
    return await service.deliver(ctx, title, files, kind=kind, record=record, sources=sources)
