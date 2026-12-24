"""What moved since the person was last told: the figures a run read, beside those of the run before. A figure is the
same one when it was read in the same way (`Recipe.identity`), whatever id it had, and each row of a list goes by its
key. Code decides from this whether a run is worth telling."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

from keystone.core.clock import today
from keystone.core.display import Display, figure
from keystone.core.reconcile import equal
from keystone.core.references import find_result, path_text, resolve, rests_on
from keystone.core.results import Result
from keystone.core.run import RunContext
from keystone.core.standing import Figure, Moved, StandingError
from keystone.core.units import TIME_KINDS, is_number, kind_of
from keystone.standing.recipes import WORKING, recipe_of

Figures = dict[str, Figure]
MOST_KEPT = 1000
READ = "read:"
"""Before the name of a whole result: whether anything in it is another than before."""


def _short(identity: str) -> str:
    return hashlib.sha256(identity.encode()).hexdigest()[:20]


def _places(value: Any, path: tuple[Any, ...] = ()) -> Iterable[tuple[Any, ...]]:
    """Where the single values in a held value stand."""
    if isinstance(value, dict | list):
        for key, inside in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _places(inside, (*path, key))
    elif value is not None:
        yield path


def read_figures(ctx: RunContext, cited: Iterable[str]) -> Figures:
    """Every value the run read or worked out, those its answer cites first, by what they are and not by their id."""
    found: Figures = {}
    refs = list(dict.fromkeys(cited))
    held = [r for rid in ctx.results.ids() if (r := ctx.results.get(rid)) is not None and _compared(r)]
    for ref in refs:
        _keep(found, ref, ctx, cited=True)
    for result in held:
        if result.source not in WORKING:
            found[READ + _identity(result.id, ctx)] = Figure(what=result.source or result.kind, value=_short(
                json.dumps(result.value, sort_keys=True, default=str)), at=result.measured_at)
        for place in _places(result.value):
            if len(found) >= MOST_KEPT:
                return found
            path = path_text(list(place))
            _keep(found, result.id + (path if path.startswith("[") else f".{path}"), ctx)
    return found


def _compared(result: Result) -> bool:
    """What people outside wrote changes all the time, and a period with the day; requests and files are no figures."""
    return result.kind in ("tool", "query", "list", "calculation") and not result.outside


def _identity(ref: str, ctx: RunContext) -> str:
    return _short(recipe_of(ref, ctx).identity)


def _keep(found: Figures, ref: str, ctx: RunContext, *, cited: bool = False) -> None:
    here = resolve(ref, ctx.results)
    if here is None or isinstance(here.value, list | dict) or not _compared(here.result):
        return
    try:
        recipe = recipe_of(ref, ctx)
    except StandingError:
        return
    found.setdefault(_short(recipe.identity), Figure(what=recipe.what, value=here.value, unit=here.unit,
                                                     at=here.result.measured_at, on=today(ctx), cited=cited))


def moved(before: Mapping[str, Figure], now: Mapping[str, Figure], display: Display, *, by: float = 0.0
          ) -> list[Moved]:
    """The cited figures that are others than before; where none was cited, all the run read. `by`: the share of its
    value a number must have moved by."""
    cited = {k: f for k, f in now.items() if f.cited}
    looked_at = cited or {k: f for k, f in now.items() if not k.startswith(READ)}
    return [_moved(before[k], f, display) for k, f in looked_at.items()
            if k in before and differs(before[k].value, f.value, by) and not _only_time_went_by(before[k], f)]


def _only_time_went_by(old: Figure, new: Figure) -> bool:
    """Whether a number of days is another only because it is a later day: a week on, what was 30 days late is 37 days
    late, and nothing has happened."""
    if kind_of(new.unit) != "days" or old.on is None or new.on is None or not (
            is_number(old.value) and is_number(new.value)):
        return False
    return equal(abs(new.value - old.value), abs((new.on - old.on).days))


def differs(old: Any, new: Any, by: float) -> bool:
    """Whether a value is another one now. `by`: the share of its value a number must have moved by."""
    if not (is_number(old) and is_number(new)):
        return bool(old != new)
    return abs(new - old) > max(by * abs(old), 1e-9 * max(abs(old), abs(new)))


def _moved(old: Figure, new: Figure, display: Display) -> Moved:
    said = Moved(what=new.what, before=figure(old.value, old.unit, display), now=figure(new.value, new.unit, display),
                 since=old.at)
    if not (is_number(old.value) and is_number(new.value)) or old.unit != new.unit or kind_of(new.unit) in (
            *TIME_KINDS, "clock"):
        return said
    unit = "points" if kind_of(new.unit) == "percent" else new.unit
    return said.model_copy(update={"by": figure(abs(new.value - old.value), unit, display),
                                   "way": "up" if new.value > old.value else "down"})


def is_new(ctx: RunContext, before: Mapping[str, Figure], now: Mapping[str, Figure], cited: Iterable[str]) -> list[str]:
    """What the answer cites that no earlier run read. A figure worked out in another way from data that is all as it
    was is nothing new."""
    found = []
    for ref in dict.fromkeys(cited):
        here = find_result(ref, ctx.results)
        if here is None or not _compared(here[0]) or resolve(ref, ctx.results) is None:
            continue
        try:
            recipe = recipe_of(ref, ctx)
        except StandingError:
            continue
        reads = [READ + _identity(r.id, ctx) for r in rests_on(here[0], ctx.results) if r.source not in WORKING]
        same = bool(reads) and all(k in before and k in now and before[k].value == now[k].value for k in reads)
        if _short(recipe.identity) not in before and not same:
            found.append(recipe.what)
    return list(dict.fromkeys(found))


def baseline(before: Mapping[str, Figure], now: Mapping[str, Figure], *, told: bool) -> Figures:
    """What the next run is compared with: the figures as they are now when the person was told, else as they last knew
    them, with those that were read for the first time."""
    kept = {**now, **before} if not told else {**before, **now}
    kept |= {k: f for k, f in now.items() if k.startswith(READ)}
    first = sorted(kept, key=lambda k: k not in now)
    return {k: kept[k].model_copy(update={"cited": False}) for k in first[:MOST_KEPT]}
