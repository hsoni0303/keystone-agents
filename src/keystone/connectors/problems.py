"""What is wrong with a project's `connectors:`, found before anybody connects an account."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING

from keystone.connectors.config import ConnectorsConfig
from keystone.connectors.protocols import Connector, Fields
from keystone.connectors.providers import built, mcp_accounts
from keystone.connectors.sealing import Sealer
from keystone.core.check import using
from keystone.core.errors import KeystoneError, Problem, setting_problem
from keystone.core.project import settings_of
from keystone.core.specs import AgentSpec
from keystone.tools import CALENDAR_TOOLS, MAIL_TOOLS

if TYPE_CHECKING:
    from keystone.agents import Keystone

NO_KEYS = ("people's accounts are not kept in plain text, and there is no key to seal them with",
           "make a key with `openssl rand -base64 32` and name it: keys: [env:CONNECTORS_KEY]")


def connector_problems(keystone: Keystone, config: ConnectorsConfig | None = None) -> list[Problem]:
    """`config`: the project's `connectors:` section unless given."""
    config, _ = settings_of(ConnectorsConfig, "connectors", keystone.project, config)
    found, providers = [], []
    for name, settings in config.providers.items():
        try:
            providers.append(built(name, settings))
        except KeystoneError as exc:
            found.append(setting_problem(f"connectors.providers.{name}",
                                         exc.message, exc.fix or "see `keystone settings connectors`"))
    try:
        providers += (servers := mcp_accounts(keystone.mcp.servers, config.providers)).values()
    except KeystoneError as exc:
        servers = {}
        found.append(setting_problem("mcp", exc.message, exc.fix or ""))
    found += _not_accepted(keystone, servers)
    try:
        Sealer(config.keys)
    except KeystoneError as exc:
        found.append(setting_problem("connectors.keys", exc.message, exc.fix or ""))
    if (config.providers or servers) and not config.keys and keystone.storage is not None:
        found.append(setting_problem("connectors.keys", *NO_KEYS))
    if config.redirect_url is None and any(not isinstance(p.sign_in, Fields) for p in providers):
        found.append(setting_problem("connectors.redirect_url", "it is not set, so a sign-in can't come back",
                                     "name the page of your app that the provider sends people back to"))
    models = keystone.models.names()
    if config.sort_model is not None and models and config.sort_model not in models:
        found.append(setting_problem("connectors.sort_model", f"there is no model '{config.sort_model}'",
                                     f"name one of: {', '.join(sorted(models))}"))
    return found if len(providers) < len(config.providers) + len(servers) else found + _unserved(keystone, providers)


def _not_accepted(keystone: Keystone, servers: Collection[str]) -> list[Problem]:
    """Servers that list their tools only to people who are signed in: agents have them from the project's lock file."""
    accepted = keystone.mcp.accepted.read() if servers else {}
    return [setting_problem(f"mcp.{name}.sign_in", "nobody has accepted the server's tools yet, and it lists them only "
                            "to people who are signed in", f"sign in once yourself: `keystone mcp accept {name}`",
                            severity="error" if _uses(name, keystone.agents) else "warning")
            for name in servers if name not in accepted]


def _uses(name: str, agents: Mapping[str, AgentSpec]) -> bool:
    return any(spec.mcp is not None and spec.mcp.server == name for spec in agents.values())


def _unserved(keystone: Keystone, providers: list[Connector]) -> list[Problem]:
    """Tools of agents that no account could ever serve."""
    offered = {o for p in providers for o in p.offers}
    found = []
    for offer, tools, on in (("mail", MAIL_TOOLS, keystone.features.mail),
                             ("calendar", CALENDAR_TOOLS, keystone.features.calendar)):
        named = [t for t in sorted(tools - set(keystone.builder.defined_tools)) if using(t, keystone.agents)]
        if on and named and offer not in offered:
            found.append(setting_problem("connectors.providers",
                                         f"{using(named[0], keystone.agents)} has {', '.join(named)}, and people "
                                         f"can connect no account with {'mail' if offer == 'mail' else 'a calendar'}",
                                         "name one under connectors.providers, or leave the tools out",
                                         severity="warning"))
    return found
