"""What somebody has accepted of a server's tools. A model reads a tool's description as it reads its own instructions,
and a server can change it at any time. `mcp.lock.json` in the project keeps each tool as it was when a person looked at
it; from then on an agent gets only what still reads the same. `keystone mcp accept <server>` writes it."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from langchain_core.tools import BaseTool

from keystone.core import hashing
from keystone.core.errors import ConfigError
from keystone.core.strict import Strict

log = logging.getLogger("keystone.mcp")

LOCK = "mcp.lock.json"
State = Literal["accepted", "changed", "new", "gone"]


class Definition(Strict):
    """All that a server says about one tool: any of it can change what a model does with it, or whether it is asked
    about."""

    description: str = ""
    parameters: dict[str, Any] = {}
    hints: dict[str, Any] = {}

    @property
    def fingerprint(self) -> str:
        return hashing.fingerprint(self.model_dump(), 64)


Lock = dict[str, dict[str, Definition]]


def definition(tool: BaseTool) -> Definition:
    parameters = tool.args_schema if isinstance(tool.args_schema, dict) else tool.args
    said = {"description": tool.description, "parameters": parameters, "hints": dict(tool.metadata or {})}
    return Definition.model_validate(json.loads(json.dumps(said, default=str)))


class Accepted:
    """The project's lock file. A server that isn't in it is not held to anything."""

    def __init__(self, root: Path) -> None:
        self.path = root / LOCK

    def read(self) -> Lock:
        if not self.path.is_file():
            return {}
        try:
            held = json.loads(self.path.read_text(encoding="utf-8"))
            return {server: {name: Definition.model_validate(d) for name, d in tools.items()}
                    for server, tools in held.items()}
        except (ValueError, AttributeError) as exc:
            raise ConfigError(f"{self.path} can't be read: {exc}",
                              fix="take it from version control, or delete it and accept each server's tools again"
                              ) from exc

    def states(self, server: str, tools: Iterable[BaseTool]) -> dict[str, State]:
        """How each tool stands to what was accepted, those included that the server no longer has."""
        known = self.read().get(server, {})
        now = {t.name: definition(t).fingerprint for t in tools}
        states: dict[str, State] = {name: "gone" for name in known if name not in now}
        for name, fingerprint in now.items():
            states[name] = "new" if name not in known else \
                "accepted" if known[name].fingerprint == fingerprint else "changed"
        return states

    def tools(self, server: str) -> dict[str, Definition]:
        """What was accepted of a server that says what it has only to people who are signed in."""
        found = self.read().get(server)
        if found is None:
            raise ConfigError(f"the MCP server '{server}' lists its tools only to people who signed in, and nobody has "
                              "accepted them for this project yet", fix=f"run `keystone mcp accept {server}`")
        return found

    def accept(self, server: str, tools: Iterable[BaseTool]) -> None:
        """Keep these tools as they are now, and forget those the server no longer has."""
        held = {**self.read(), server: {t.name: definition(t) for t in tools}}
        plain = {name: {tool: d.model_dump() for tool, d in sorted(of.items())} for name, of in sorted(held.items())}
        self.path.write_text(json.dumps(plain, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def only(self, server: str, tools: list[BaseTool], *, trusted: bool) -> list[BaseTool]:
        """The tools an agent may have. One that changed, or came later, stays out until somebody has looked at it."""
        if server not in self.read():
            if not trusted and tools:
                log.warning("nobody has accepted what the tools of the MCP server '%s' say about themselves, and that "
                            "may change: look at them with `keystone mcp tools %s`, then `keystone mcp accept %s`",
                            server, server, server)
            return tools
        states = self.states(server, tools)
        for name, state in states.items():
            if state in ("changed", "new"):
                log.warning("the tool '%s' of the MCP server '%s' is left out: it is %s since its tools were accepted "
                            "(`keystone mcp tools %s` shows it)", name, server, state, server)
        return [t for t in tools if states[t.name] == "accepted"]
