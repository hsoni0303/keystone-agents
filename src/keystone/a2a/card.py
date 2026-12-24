"""The agent card: what a served agent tells other agents about itself, built from its spec and `a2a.serve`."""

from __future__ import annotations

from a2a.types.a2a_pb2 import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    APIKeySecurityScheme,
    HTTPAuthSecurityScheme,
    SecurityRequirement,
    SecurityScheme,
    StringList,
)

from keystone.__about__ import __version__
from keystone.a2a.config import JSON, TEXT, A2AConfig, CardSkill

CALLER_HEADER = "X-A2A-Caller-Key"
VERSIONS = ("1.0", "0.3")


def agent_card(config: A2AConfig, agent: str, *, label: str, description: str, url: str, reads_files: bool = False
               ) -> AgentCard:
    """`url`: where the agent is served, as callers reach it."""
    served = config.serve[agent]
    about = served.description or description or label
    skills = served.skills or [CardSkill(id=agent, name=label, description=about)]
    schemes = {"person": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(
        scheme="Bearer", description="the token of the person who asks: the agent works as them, with their rights"))}
    if config.require_caller:
        schemes["caller"] = SecurityScheme(api_key_security_scheme=APIKeySecurityScheme(
            location="header", name=CALLER_HEADER, description="the key this server knows the calling app by"))
    return AgentCard(
        name=label, description=about, version=__version__,
        supported_interfaces=[AgentInterface(url=f"{url}/{path}", protocol_binding=binding, protocol_version=version)
                              for version in VERSIONS for binding, path in (("JSONRPC", "jsonrpc"),
                                                                            ("HTTP+JSON", "rest"))],
        capabilities=AgentCapabilities(streaming=True, push_notifications=any(
            caller.push_urls for caller in config.callers_of(agent).values())),
        security_schemes=schemes,
        security_requirements=[SecurityRequirement(schemes={name: StringList() for name in schemes})],
        default_input_modes=[TEXT, *(["application/octet-stream"] if reads_files else [])],
        default_output_modes=[TEXT, JSON],
        skills=[AgentSkill(id=s.id, name=s.name or s.id.replace("_", " ").capitalize(), description=s.description
                           or about, examples=s.examples, tags=s.tags or [s.id]) for s in skills])
