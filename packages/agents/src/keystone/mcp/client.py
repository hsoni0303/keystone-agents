"""The MCP client: an agent connects to its own scopes of a server. Tool lists are read once per (server, scopes)
through `langchain-mcp-adapters` and each tool's facts come from its `_meta`; every call carries the scopes, the
partition and the person's own token. What a tool returns is held in the run's result store (G1) with the lists'
counts exactly as the server measured them, and the model gets the view."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
from typing import Annotated, Any

import httpx
from langchain_core.tools import BaseTool, InjectedToolArg, StructuredTool, ToolException

from keystone.core.connectors import ConnectorError, ExpiredError, OwnAccounts, SignInAgainError
from keystone.core.errors import ConfigError, NotFoundError, require_extra
from keystone.core.fencing import fence
from keystone.core.holding import heard, hold, refused, view_of
from keystone.core.http import bearer, status_of
from keystone.core.results import ListInfo
from keystone.core.run import RunContext, current
from keystone.core.specparts import McpBinding
from keystone.core.tooling import with_meta
from keystone.mcp.accepted import Accepted
from keystone.mcp.away import Away, AwayError, away
from keystone.mcp.config import McpServerConfig
from keystone.mcp.facts import PARTITION_HEADER, SCOPES_HEADER, Paging, ToolFacts, facts_from, has_facts
from keystone.mcp.kept import KEPT_AT, KeptReads
from keystone.mcp.reads import Gate, View, once, read_whole
from keystone.mcp.sessions import over_shared

log = logging.getLogger("keystone.mcp")

Key = tuple[str, tuple[str, ...]]


def connection(config: McpServerConfig, scopes: Iterable[str], root: Path) -> dict[str, Any]:
    """The adapter's connection for one server and scope set (the person's token is added per call). `root`: the
    project's folder, where a program runs."""
    if config.command:
        return {"transport": "stdio", "command": config.command, "args": config.args, "env": config.env,
                "cwd": root / (config.cwd or ""),
                "session_kwargs": {"read_timeout_seconds": timedelta(seconds=config.timeout)}}
    headers = dict(config.headers)
    scoped = sorted(scopes)
    if scoped:
        headers[SCOPES_HEADER] = ",".join(scoped)
    if config.partition:
        headers[PARTITION_HEADER] = config.partition
    return {"transport": config.transport, "url": config.url, "headers": headers, "timeout": config.timeout}


def _person_token(config: McpServerConfig) -> Any:
    async def add_token(request: Any, handler: Any) -> Any:
        if config.sends_token and request.runtime is not None:
            bearer = current(request.runtime).principal.bearer()
            if bearer:
                request = request.override(headers={**(request.headers or {}), **bearer})
        return await handler(request)

    return add_token


def _own_account(server: str) -> Any:
    """Each call goes out with the token of the person's own account at the server. One that isn't taken is renewed and
    the call made again: the server refused it before it did anything."""
    async def add_token(request: Any, handler: Any) -> Any:
        if request.runtime is None:
            raise SignInAgainError(f"nobody is there to sign in to {server}")
        ctx = current(request.runtime)
        accounts: OwnAccounts | None = ctx.service("connectors")
        if accounts is None:
            raise SignInAgainError(f"nobody can connect an account with {server} here", fix="say so")

        async def call(token: str) -> Any:
            try:
                return await handler(request.override(headers={**(request.headers or {}), **bearer(token)}))
            except Exception as exc:
                status = status_of(exc)
                if status == httpx.codes.UNAUTHORIZED:
                    raise ExpiredError from exc
                if status == httpx.codes.FORBIDDEN:
                    raise ConnectorError(f"{server} doesn't let the person do that with the rights they gave") from exc
                raise

        return await accounts.as_person(ctx.principal, server, call)

    return add_token


def _between(server: str, config: McpServerConfig, link: dict[str, Any]) -> tuple[list[Any], set[str]]:
    """What stands between an agent's call and the server, and the set that says which calls only read: it is filled
    once the tools are known."""
    reads = set[str]()
    whose = _own_account(server) if config.sign_in else _person_token(config)
    return [whose, over_shared(link, current, reads, trace=config.sends_trace)], reads


def _plain(data: Any) -> View:
    """Data of a server that says nothing of its lists."""
    return {"data": data, "lists": {}, "notes": []}


def _view(content: Any, artifact: Any) -> View:
    """What a tool answered as `{data, lists, notes}`: a keystone server's own view, other JSON, or plain text."""
    structured = artifact.get("structured_content") if isinstance(artifact, dict) else None
    if isinstance(structured, dict) and isinstance(structured.get("view"), dict):
        return {**_plain(None), **structured["view"]}
    text = content if isinstance(content, str) else "".join(
        b.get("text", "") for b in content if isinstance(b, dict)) if isinstance(content, list) else ""
    try:
        value = json.loads(text)
    except ValueError:
        return _plain({"text": text} if text.strip() else None)
    if isinstance(value, dict) and "data" in value and "lists" in value:
        return _plain(None) | value
    return _plain(value)


def _error_text(exc: ToolException) -> str:
    blocks = getattr(exc, "tool_content", None)
    if isinstance(blocks, list):
        return " ".join(str(b.get("text", "")) for b in blocks if isinstance(b, dict)).strip() or str(exc)
    return str(exc)


def _only_reads(name: str, metadata: dict[str, Any], config: McpServerConfig) -> bool:
    """Whether a tool may run without approval: the project says so, or a trusted server does."""
    if any(fnmatchcase(name, pattern) for pattern in config.reads):
        return True
    if not config.trusted:
        return False
    meta = metadata.get("_meta")
    return facts_from(meta).risk != "write" if has_facts(meta) else metadata.get("readOnlyHint") is True


def _lists(view: View, facts: ToolFacts) -> dict[str, ListInfo]:
    """The answer's lists and whether they are whole, as the server measured them."""
    lists = {k: ListInfo(returned=int(v.get("returned", 0)), total=v.get("total"),
                         truncated=bool(v.get("truncated")), first=v.get("first"))
             for k, v in (view.get("lists") or {}).items()}
    return {k: ListInfo(returned=v.returned, total=v.returned) for k, v in lists.items()} if facts.whole else lists


def _paging(facts: ToolFacts, args: dict[str, Any]) -> Paging | None:
    """How a call's lists come in pages. One that asks for several values at once is answered with a table made of
    their lists, which has no next page."""
    if facts.paging is not None and facts.batch and isinstance(args.get(facts.batch.argument), list):
        return facts.paging.model_copy(update={"offset": None})
    return facts.paging


@dataclass
class Keeper:
    """One server's kept reads, and the tool that says whether its data is still the same."""

    kept: KeptReads
    status: BaseTool | None = None

    async def stamp(self, runtime: Any) -> str | None:
        call: Any = getattr(self.status, "coroutine", None)
        if call is None:
            return None

        async def read() -> View:
            return _view(*await call(runtime=runtime))

        try:
            return self.kept.stamp(await once(current(runtime), f"stamp of {self.kept.folder}", read))
        except ToolException as exc:
            log.warning("the server doesn't say how fresh its data is, so its reads aren't kept: %s", _error_text(exc))
            return None

    async def read(self, runtime: Any, read: Callable[[], Awaitable[View]], *what: Any) -> View:
        stamp = await self.stamp(runtime)
        if stamp is None:
            return await read()
        return await self.kept.get(self.kept.key(current(runtime).principal, stamp, *what), read)


def _not_done(ctx: RunContext, name: str, exc: ToolException | ConnectorError, server: str, outside: bool
              ) -> tuple[str, dict[str, Any]]:
    """Why a call came to nothing: the person's account didn't let it through, or in the server's own words. Those of
    one that isn't trusted are words from outside."""
    if isinstance(exc, ConnectorError):
        if isinstance(exc, SignInAgainError):
            ctx.emit("connection.needed", provider=server, why=exc.message)
        return refused(f"{name} was not done: {exc.advice}")
    why = _error_text(exc)
    if outside:
        heard(ctx, name, name, why)
        why = fence(why, name, "error")
    return refused(f"{name} refused: {why}")


def keystone_tool(inner: BaseTool, binding: McpBinding, config: McpServerConfig, gate: Gate,
                  keeper: Keeper | None = None) -> BaseTool:
    """An adapter tool as a keystone data tool: it holds what comes back and answers with the view."""
    server = binding.server
    metadata = dict(inner.metadata or {})
    facts: ToolFacts = facts_from(metadata.get("_meta")) if config.trusted else ToolFacts()
    outside = not config.trusted or facts.outside
    name = inner.name
    reads = _only_reads(name, metadata, config)
    described = config.trusted and has_facts(metadata.get("_meta"))
    call = getattr(inner, "coroutine", None)
    if call is None:
        raise ConfigError(f"MCP tool '{name}' cannot be called asynchronously")

    async def ask(runtime: Any, args: dict[str, Any]) -> View:
        async def one(given: dict[str, Any]) -> View:
            async with gate.slot():
                return _view(*await call(runtime=runtime, **given))

        async def read() -> View:
            return await read_whole(one, args, _paging(facts, args) if config.whole_lists else None, config.max_rows)

        async def kept() -> View:
            if keeper is None or facts.risk != "read" or not keeper.kept.keeps(name):
                return await read()
            return await keeper.read(runtime, read, config.partition, sorted(binding.scopes), name, args)

        if not (reads and described):
            return await read()
        if not config.once:
            return await kept()
        key = json.dumps([server, sorted(binding.scopes), name, args], sort_keys=True, default=str)
        return await once(current(runtime), key, kept)

    async def run(runtime: Annotated[Any, InjectedToolArg()] = None, **args: Any) -> tuple[str, dict[str, Any]]:
        ctx = current(runtime)
        try:
            view = await ask(runtime, args)
        except (ToolException, ConnectorError) as exc:
            return _not_done(ctx, name, exc, server, outside)
        if view["data"] is None:
            return refused(f"{name} answered with nothing that can be read as text or data.")
        kept_at = view.get(KEPT_AT)
        result = hold(ctx, view.get("data"), kind="tool", source=name, args=args, units=facts.units,
                      meanings=facts.meanings, lists=_lists(view, facts), outside=outside, as_of=facts.as_of,
                      origin=facts.origin,
                      caveats=[] if outside else list(view.get("notes") or []),
                      fresh_at=datetime.fromisoformat(kept_at) if kept_at else None)
        ctx.emit("results.held", result_id=result.id, kind=result.kind, source=name, server=server)
        return view_of(ctx, result)

    made = StructuredTool(name=name, description=inner.description, args_schema=inner.args_schema, coroutine=run,
                          response_format="content_and_artifact")
    return with_meta(made, kind=facts.kind, scope=facts.scope, risk=facts.risk if reads else "write",
                     whole=facts.whole, holds=True, outside=outside,
                     repeatable=config.trusted and metadata.get("idempotentHint") is True, units=facts.units,
                     meanings=facts.meanings)


class McpClient:
    """Lists and caches each (server, scopes) once; `tools` is then synchronous, so agents can be built anywhere."""

    def __init__(self, servers: dict[str, McpServerConfig] | None = None, root: Path | None = None) -> None:
        self.servers = dict(servers or {})
        self.root = root or Path.cwd()
        self.accepted = Accepted(self.root)
        self._keepers = {name: Keeper(KeptReads(name, c.keep, self.root))
                         for name, c in self.servers.items() if c.keep}
        self._listed: dict[Key, list[BaseTool]] = {}
        self.away = Away()
        self._gates = {name: Gate(c.max_parallel) for name, c in self.servers.items()}
        self._lock = asyncio.Lock()

    @staticmethod
    def key(binding: McpBinding) -> Key:
        return binding.server, tuple(sorted(binding.scopes))

    def server(self, name: str) -> McpServerConfig:
        if name not in self.servers:
            raise NotFoundError(f"no MCP server named '{name}'", fix=f"define it under `mcp:` (known: "
                                f"{', '.join(sorted(self.servers)) or 'none'})")
        return self.servers[name]

    async def prepare(self, bindings: Iterable[McpBinding], *, refresh: bool = False, strict: bool = False) -> bool:
        """List the tools of every binding not listed yet. True when a server that was away is back, so that agents
        made without its tools have to be made again. `strict`: a server that doesn't answer is an error."""
        async with self._lock:
            for binding in bindings:
                key = self.key(binding)
                if key in self._listed and not refresh:
                    self.away.ask_again(key, partial(self._list, binding))
                    continue
                try:
                    await self._list(binding)
                except AwayError as exc:
                    if strict:
                        raise
                    self.away.note(key, exc)
                    known = binding.server in self.accepted.read()
                    self._listed.setdefault(key, self._made(binding, self._as_accepted(binding) if known else []))
        return self.away.any_back()

    async def _list(self, binding: McpBinding) -> None:
        config, keeper = self.server(binding.server), self._keepers.get(binding.server)
        if keeper is not None and keeper.status is None:
            keeper.status = await self._status_tool(binding.server, config)
        found = self._as_accepted(binding) if config.sign_in else self.accepted.only(
            binding.server, await self.offered(binding), trusted=config.trusted)
        self._listed[self.key(binding)] = self._made(binding, found)
        self.away.returned(self.key(binding))

    def _made(self, binding: McpBinding, found: list[BaseTool]) -> list[BaseTool]:
        config, server = self.server(binding.server), binding.server
        return [keystone_tool(t, binding, config, self._gates[server], self._keepers.get(server)) for t in found]

    def lacks(self, binding: McpBinding) -> bool:
        """Whether the server is away and nothing is known of its tools."""
        key = self.key(binding)
        return key in self.away.errors and not self._listed.get(key)

    async def offered(self, binding: McpBinding, token: str | None = None) -> list[BaseTool]:
        """A server's tools as it describes them now, whether anybody accepted them or not. `token`: of somebody who is
        signed in there."""
        return await self._load(binding.server, self.server(binding.server), binding.scopes, token)

    async def _load(self, server: str, config: McpServerConfig, scopes: Iterable[str], token: str | None = None
                    ) -> list[BaseTool]:
        adapters = require_extra("langchain_mcp_adapters.tools", "mcp")
        link = connection(config, scopes, self.root)
        if token:
            link["headers"] |= bearer(token)
        between, reads = _between(server, config, link)
        try:
            found: list[BaseTool] = await adapters.load_mcp_tools(None, connection=link, server_name=server,
                                                                  tool_interceptors=between)
        except Exception as exc:
            raise away(server, config, exc) from exc
        reads |= {t.name for t in found if _only_reads(t.name, dict(t.metadata or {}), config)}
        return found

    def _as_accepted(self, binding: McpBinding) -> list[BaseTool]:
        """The tools of a server that lists them only to people who are signed in, as somebody accepted them. So all
        people have the same agent, and it is there before the first of them has connected an account."""
        adapters, types = require_extra("langchain_mcp_adapters.tools", "mcp"), require_extra("mcp.types", "mcp")
        config, server = self.server(binding.server), binding.server
        link = connection(config, binding.scopes, self.root)
        between, reads = _between(server, config, link)
        found = []
        for name, said in self.accepted.tools(server).items():
            hints = dict(said.hints)
            tool = types.Tool.model_validate({"name": name, "description": said.description,
                                              "inputSchema": said.parameters, "_meta": hints.pop("_meta", None),
                                              "annotations": hints or None})
            found.append(adapters.convert_mcp_tool_to_langchain_tool(None, tool, connection=link, server_name=server,
                                                                     tool_interceptors=between))
            if _only_reads(name, said.hints, config):
                reads.add(name)
        return found

    async def _status_tool(self, server: str, config: McpServerConfig) -> BaseTool:
        name = config.keep.changes_with if config.keep else ""
        for tool in await self._load(server, config, ()):
            if tool.name == name:
                return tool
        raise ConfigError(f"mcp.{server}.keep: the server has no tool '{name}'",
                          fix="name the tool whose answer changes when its data does")

    def tools(self, binding: McpBinding) -> list[BaseTool]:
        listed = self._listed.get(self.key(binding))
        if listed is None:
            raise ConfigError(f"MCP tools for '{binding.server}' {list(binding.scopes)} were not listed yet",
                              fix="await McpClient.prepare(...) (Keystone does this before each question)")
        wanted = set(binding.tools) if binding.tools is not None else None
        return [t for t in listed if wanted is None or t.name in wanted]
