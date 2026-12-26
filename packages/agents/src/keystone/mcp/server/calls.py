"""One tool call, end to end and independent of the MCP framework: who is calling (from headers), partition and token
rules, argument checks, the read (or one read per value for a batch), and the view. Refusals say why."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field, replace
from typing import Any

from pydantic import BaseModel

from keystone.core.http import bearer
from keystone.mcp.facts import SCOPES_HEADER
from keystone.mcp.server.arguments import COMMON, arguments_model, check, offered
from keystone.mcp.server.catalog import Catalog, Operation
from keystone.mcp.server.config import ServiceConfig
from keystone.mcp.server.upstream import Upstream
from keystone.mcp.server.views import Cut, make_view

log = logging.getLogger("keystone.mcp.server")
CORRELATION_HEADER = "x-correlation-id"
DETAIL_CHARS = 300
"""Of what a source says when it refuses."""


@dataclass(frozen=True)
class Caller:
    scopes: frozenset[str] | None = None
    partition: str | None = None
    bearer: str | None = field(default=None, repr=False)
    correlation: str | None = None


def caller_from(headers: dict[str, str], config: ServiceConfig) -> Caller:
    """The caller as its headers describe it. No scopes header means the whole service (tests, admin)."""
    lower = {k.lower(): v for k, v in headers.items()}
    raw = lower.get(SCOPES_HEADER)
    scopes = frozenset(s.strip() for s in raw.split(",") if s.strip()) if raw is not None else None
    header = config.partition.header.lower() if config.partition else None
    auth = lower.get("authorization", "")
    return Caller(scopes=scopes, partition=lower.get(header) if header else None,
                  bearer=auth[7:].strip() if auth.lower().startswith("bearer ") else None,
                  correlation=lower.get(CORRELATION_HEADER))


@dataclass
class Outcome:
    view: dict[str, Any] | None = None
    traces: list[dict[str, Any]] = field(default_factory=list)
    refusal: str | None = None

    def structured(self) -> dict[str, Any]:
        return {"view": self.view, "trace": self.traces}


class Calls:
    def __init__(self, config: ServiceConfig, catalog: Catalog, upstream: Upstream) -> None:
        self.config = config
        self.catalog = catalog
        self.upstream = upstream
        self.models: dict[str, type[BaseModel]] = {op.name: arguments_model(op, config) for op in catalog.tools()}
        self.slots = asyncio.Semaphore(config.max_parallel)

    def visible(self, op: Operation, caller: Caller) -> bool:
        return caller.scopes is None or op.facts.scope in caller.scopes

    def _refusal(self, op: Operation, arguments: dict[str, Any], caller: Caller) -> str | None:
        if not self.visible(op, caller):
            return f"'{op.name}' is outside this agent's scopes ({', '.join(sorted(caller.scopes or [])) or 'none'})"
        if self.config.require_token and not caller.bearer:
            return "this source needs the person's own sign-in, and the call carried none"
        rule = self.config.partition
        if rule is not None:
            if caller.partition is None and rule.required:
                return f"this source needs a {rule.param}; the call named none"
            if caller.partition is not None and rule.values and caller.partition not in rule.values:
                return f"'{caller.partition}' is not a {rule.param} this source offers ({', '.join(rule.values)})"
            allowed = {p.name for p in offered(op, self.config, caller.partition)} | {*COMMON}
            refused = sorted((set(arguments) - allowed) & {p.name for p in op.params})
            if refused:
                return f"{', '.join(refused)} cannot be chosen here: it is set by the {rule.param} you work in"
        return None

    async def call(self, op: Operation, arguments: dict[str, Any], caller: Caller) -> Outcome:
        refusal = self._refusal(op, arguments, caller)
        checked = check(self.models[op.name], arguments) if refusal is None else refusal
        if isinstance(checked, str):
            log.info(json.dumps({"tool": op.name, "refused": checked, "correlation": caller.correlation}))
            return Outcome(refusal=checked)
        limit = int(checked.pop("limit"))
        cut = Cut(limit, int(checked.get(self.config.paging.offset_param) or 0), checked.pop("fields", None),
                  sliced=not op.paged)
        if not op.paged and op.param(self.config.paging.offset_param) is None:
            checked.pop(self.config.paging.offset_param, None)
        rule = self.config.partition
        if rule is not None and caller.partition is not None and op.param(rule.param) is not None:
            checked[rule.param] = caller.partition
        if op.paged:
            most = getattr(op.param(self.config.paging.limit_param), "schema_", {}).get("maximum")
            asked = limit + 1 if most is None else min(limit + 1, int(most))
            checked[self.config.paging.limit_param] = asked
            cut = replace(cut, full=asked if asked <= limit else None)
        batch = op.facts.batch
        values = checked.get(batch.argument) if batch else None
        if batch and isinstance(values, list):
            if len(values) > batch.max:
                return Outcome(refusal=f"{batch.argument} takes at most {batch.max} values; split the list")
            outcome = await self._batch(op, checked, batch.argument, values, caller, cut)
        else:
            outcome = await self._one(op, checked, caller, cut)
        log.info(json.dumps({"tool": op.name, "correlation": caller.correlation, "trace": outcome.traces,
                             "refused": outcome.refusal}))
        return outcome

    def _headers(self, caller: Caller) -> dict[str, str]:
        return bearer(caller.bearer) | ({CORRELATION_HEADER: caller.correlation} if caller.correlation else {})

    async def _one(self, op: Operation, args: dict[str, Any], caller: Caller, cut: Cut) -> Outcome:
        if odd := [p.name for p in op.params if p.where == "path" and str(args.get(p.name, "-")) in ("", ".", "..")]:
            return Outcome(refusal=f"{', '.join(odd)}: this would name another address")
        async with self.slots:
            status, body, traced = await self.upstream.read(op, args, self._headers(caller))
        if status >= 400:
            detail = body.get("detail") if isinstance(body, dict) else body
            return Outcome(traces=[traced], refusal=f"the source answered {status}: {str(detail)[:DETAIL_CHARS]}")
        rule = self.config.tools.get(op.name)
        view = make_view(body, cut, keys=rule.keys if rule else [],
                         forbidden=frozenset(self.config.forbidden_fields))
        return Outcome(view=view, traces=[traced])

    async def _batch(self, op: Operation, args: dict[str, Any], argument: str, values: list[Any], caller: Caller,
                     cut: Cut) -> Outcome:
        """One read per value, in parallel under the process cap, answered as one table: each row carries its value,
        and a value that failed carries its error instead of rows."""
        found = await asyncio.gather(*(self._one(op, {**args, argument: v}, caller, cut) for v in values))
        rows: list[dict[str, Any]] = []
        notes: list[str] = []
        truncated = False
        for value, outcome in zip(values, found, strict=True):
            if outcome.view is None:
                rows.append({argument: value, "error": outcome.refusal})
                continue
            data, lists = outcome.view["data"], outcome.view["lists"]
            listed = next((name for name in lists), None)
            if listed is None:
                rows.append({argument: value, **data})
            else:
                rows.extend({argument: value, **row} for row in data[listed])
                truncated = truncated or bool(lists[listed]["truncated"])
            notes.extend(f"{argument}={value}: {n}" for n in outcome.view["notes"])
        view = {"data": {"rows": rows}, "notes": notes,
                "lists": {"rows": {"returned": len(rows), "truncated": truncated, "total": None}}}
        return Outcome(view=view, traces=[t for o in found for t in o.traces])
