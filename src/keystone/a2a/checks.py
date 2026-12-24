"""What `keystone check` says about agents elsewhere and agents served to others."""

from __future__ import annotations

from urllib.parse import urlsplit

from keystone.a2a.config import A2AConfig
from keystone.core.check import Locate, not_installed
from keystone.core.errors import Location, Problem, Severity
from keystone.core.http import this_machine
from keystone.core.specs import AgentSpec, RemoteSpec


def _problem(code: str, message: str, where: Location, fix: str, severity: Severity = "error") -> Problem:
    return Problem(code=f"a2a.{code}", message=message, location=where, fix=fix, severity=severity)


def problems(agents: dict[str, AgentSpec], entry: list[str], config: A2AConfig, *, on: bool, dev_auth: bool,
             locate: Locate | None = None) -> list[Problem]:
    """`on`: the feature is. `dev_auth`: the server believes whoever says who they are."""
    locate = locate or (lambda path: Location(path=".".join(map(str, path))))
    remotes = {name: spec for name, spec in agents.items() if isinstance(spec, RemoteSpec)}
    if not remotes and not config.serve:
        return []
    found = [p for name, spec in remotes.items() for p in _of_remote(name, spec, entry, on, locate)]
    found += not_installed("agents elsewhere need", "a2a", "a2a", where=locate(("a2a",)))
    return found + (_of_serving(agents, config, dev_auth, locate) if on else [])


def _of_remote(name: str, spec: RemoteSpec, entry: list[str], on: bool, locate: Locate) -> list[Problem]:
    where, found = locate(("agents", name)), []
    if not on:
        found.append(_problem("off", f"{name} is an agent elsewhere, and `features.a2a` is off", where,
                              "switch it on, or remove the member"))
    if name in entry:
        found.append(_problem("entry", f"{name} is an agent elsewhere: people here can't talk to it directly", where,
                              "make it a member of an orchestrator, and that one the entry"))
    parts, secret = urlsplit(spec.a2a.url), spec.a2a.auth != "none" or spec.a2a.headers
    if secret and parts.scheme == "http" and not this_machine(parts.hostname or ""):
        found.append(_problem("not_encrypted", f"{name}: a secret would go to {parts.hostname} over plain http",
                              locate(("agents", name, "a2a", "url")), "use its https address", "warning"))
    return found


def _of_serving(agents: dict[str, AgentSpec], config: A2AConfig, dev_auth: bool, locate: Locate) -> list[Problem]:
    found = []
    for name, served in config.serve.items():
        where = locate(("a2a", "serve", name))
        if name not in agents:
            found.append(_problem("unknown_agent", f"a2a.serve names '{name}', which is no agent here", where,
                                  f"use some of: {', '.join(sorted(agents))}"))
        elif isinstance(agents[name], RemoteSpec):
            found.append(_problem("unknown_agent", f"a2a.serve names '{name}', which is an agent elsewhere", where,
                                  "have its callers ask it directly"))
        if unknown := sorted(set(served.callers or ()) - set(config.callers)):
            found.append(_problem("unknown_caller", f"a2a.serve.{name}: no caller named {', '.join(unknown)}", where,
                                  f"define a2a.callers.{unknown[0]} with its key"))
        elif config.require_caller and not config.callers_of(name):
            found.append(_problem("no_callers", f"nobody may call {name}: no caller is known", where,
                                  "define a2a.callers.<name>: {key: env:NAME}, or set a2a.require_caller: false"))
    if config.serve and dev_auth:
        found.append(_problem("dev_auth", "agents can't be served to others with server.auth: dev, which believes "
                              "whoever says who they are", locate(("a2a", "serve")),
                              "set server.auth: {impl: pkg.mod:Provider}, which checks the person's token; the server "
                              "does not start before", "warning"))
    return found
