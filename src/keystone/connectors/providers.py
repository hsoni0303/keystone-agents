"""The accounts a project lets people connect, made from its settings: a kind of ours, a plug-in's, or a class of the
project's own."""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Mapping
from typing import Any

from keystone.connectors.protocols import CONNECTORS, Calendar, Connector, MailBox
from keystone.core.errors import ConfigError, KeystoneError
from keystone.core.plugins import build_impl, import_object
from keystone.mcp.config import McpServerConfig

OURS = {"imap": "keystone.connectors.imap:Imap", "google": "keystone.connectors.google:Google",
        "microsoft": "keystone.connectors.microsoft:Microsoft", "caldav": "keystone.connectors.caldav:CalDav"}
METHODS: dict[str, Any] = {"mail": MailBox, "calendar": Calendar}


def built(name: str, settings: Mapping[str, Any]) -> Connector:
    """The connector of `connectors.providers.<name>`."""
    try:
        made = build_impl(settings) if "impl" in settings else _of_kind(settings)
    except KeystoneError:
        raise
    except (TypeError, ValueError) as exc:  # a setting it doesn't have or can't use; its value may be a secret
        raise ConfigError(f"connectors.providers.{name}: {_unknown(settings) or 'its settings are not right'}",
                          fix="see `keystone settings connectors`") from exc
    if not isinstance(made, Connector):
        raise ConfigError(f"connectors.providers.{name} is no Connector", fix=(
            "derive the class from keystone.connectors.Connector"))
    if wrong := [o for o in made.offers if o not in METHODS or not isinstance(made, METHODS[o])] or not made.offers:
        raise ConfigError(f"connectors.providers.{name} offers {wrong if made.offers else 'nothing'}, without the "
                          "methods for it", fix="see keystone.connectors.MailBox and Calendar")
    return made


def mcp_accounts(servers: Mapping[str, McpServerConfig], taken: Iterable[str] = ()) -> dict[str, Connector]:
    """The MCP servers where each person has an account, by their names under `mcp:`. `taken`: other accounts' names."""
    wanted = {name: config for name, config in servers.items() if config.sign_in is not None}
    if both := sorted(set(wanted) & set(taken)):
        raise ConfigError(f"'{both[0]}' is a provider under `connectors:` and an MCP server with `sign_in`",
                          fix="give one of them another name")
    if not wanted:
        return {}
    from keystone.connectors.mcp_server import McpServer

    return {name: McpServer(name, config) for name, config in wanted.items()}


def _of_kind(settings: Mapping[str, Any]) -> Any:
    rest = dict(settings)
    kind = str(rest.pop("kind", ""))
    if kind not in OURS and kind not in CONNECTORS:
        raise ConfigError(f"there is no kind of account '{kind}'", fix=(
            f"use one of {', '.join(sorted({*OURS, *CONNECTORS.names()}))}, or `impl:` for a class of your own"))
    return (CONNECTORS.get(kind) if kind in CONNECTORS else import_object(OURS[kind]))(**rest)


def _unknown(settings: Mapping[str, Any]) -> str | None:
    """What the settings of one of our kinds lack or have too much."""
    if settings.get("kind") not in OURS:
        return None
    takes = inspect.signature(import_object(OURS[settings["kind"]])).parameters
    needs = {n for n, p in takes.items() if p.default is p.empty}
    wrong = [f"it has no setting '{n}'" for n in settings if n not in takes and n != "kind"]
    wrong += [f"it needs `{n}`" for n in sorted(needs - set(settings))]
    return "; ".join(wrong) or None
