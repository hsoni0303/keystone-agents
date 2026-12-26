"""What a person may use here: each feature, on or off, and why it is off (not built yet, switched off, the pack
has no file for it, a role it needs). `GET /capabilities` lists them so a client can hide what is off, and routes
refuse a feature that is off for the caller with the same reason (`requires`)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from functools import partial
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from pydantic import BaseModel

from keystone.agents.elsewhere import works_with_others
from keystone.artifacts.apps import has_pages
from keystone.core.features import Features
from keystone.core.pack import FILES as PACK_FILES
from keystone.core.principal import Principal
from keystone.observability.observer import observing
from keystone.server.auth import Person
from keystone.server.config import ServerConfig, served_agents
from keystone.server.errors import Refused

if TYPE_CHECKING:
    from keystone.agents import Keystone

CHAT = "chat"
FILES = "files"
ARTIFACTS = "artifacts"
APPS = "apps"
KNOWLEDGE = "rag"
REQUESTS = "requests"
MEMORY = "memory"
AGENT_EDITING = "agent_editing"
CHAT_SEARCH = "chat_search"
OTHER_AGENTS = "a2a"
STANDING = "standing"
CHANNELS = "channels"
DEPTH = "depth"
BINDERS = "binders"
OWN_AGENTS = "own_agents"
SHARES = "shares"
NOTES = "notes"
SKILLS = "skills"
PREFERENCES = "preferences"
NOTICES = "notices"
TOGETHER = "together"
BRIEF = "brief"
TODOS, FOLDER = "todos", "folder"
MAIL, CALENDAR, ACCOUNTS = "mail", "calendar", "accounts"
RULES = "rules"
VOICE, CALLS = "voice", "calls"
STEERING = "steering"
CHAT_APPS = "chat_apps"
COMPUTER = "computer"
FEEDBACK = "feedback"
FEEDBACK_REVIEW = "feedback_review"
JUDGES = "judges"
SPENDING = "spending"
ADVISOR, RUBRIC, SOURCES, RESEARCH = "advisor", "rubric", "sources", "research"
BY_SECTION = (CHANNELS, BINDERS, SHARES, NOTES, SKILLS, PREFERENCES, NOTICES, BRIEF, TODOS, FOLDER, VOICE,
              CHAT_APPS, OWN_AGENTS)
"""Features that are used where the project has their section, or an agent their tools: their service says."""
PARTS = ("browser", "terminal", "screen")
NO_COMPUTER = "no agent here has `computer:`"
NOT_USED = {
    FILES: "no agent here has the tool read_attachment",
    ARTIFACTS: "no agent here has the tool make_artifact",
    APPS: "no agent here makes files, or artifacts.kinds does not name `app`",
    REQUESTS: "no agent here has the tool draft_request and a kind of request to draft",
    STANDING: "no agent here may work by itself",
    MEMORY: "no agent here remembers: the project has no `memory:`",
    KNOWLEDGE: "no agent here has a collection to search",
    OTHER_AGENTS: "no agent here is served to other agents or has one elsewhere in its team",
    CHANNELS: "the project has no `channels:`, and no agent the tool open_thread",
    DEPTH: "the project has no `depth:`",
    BINDERS: "the project has no `binders:`",
    OWN_AGENTS: "the project has no `own_agents:`",
    SHARES: "the project has no `shares:`",
    NOTES: "the project has no `notes:`, and no agent the tool read_notes",
    SKILLS: "the project has no `skills:`, and no agent the tool skill",
    PREFERENCES: "the project has no `preferences:`",
    NOTICES: "the project has no `notices:`",
    TOGETHER: "no agent here leads a team with `together:`",
    BRIEF: "the project has no `brief:`, or no `notices:` to tell it by",
    TODOS: "the project has no `todos:`, and no agent the tool add_todo",
    FOLDER: "the project has no `folder:`, and no agent the tool save_data or open_file",
    **dict.fromkeys((MAIL, CALENDAR), "the project has no `connectors:` with a provider for it"),
    ACCOUNTS: "the project has no `connectors:` with a provider, and no MCP server with `sign_in:`",
    RULES: "the project has no `approvals:`",
    FEEDBACK: "the project has no `observability.feedback`",
    FEEDBACK_REVIEW: "observability.feedback.readers names no role that may",
    JUDGES: "the project has no `observability.judges`",
    ADVISOR: "no agent here has an `advisor:`",
    RUBRIC: "no agent here has a `rubric:` for its answer or report",
    SOURCES: "no agent here has `sources:` for its answer or report",
    RESEARCH: "no agent here has `research:`",
    SPENDING: "the project has no `spending:`",
    VOICE: "the project has no `voice:` with `stt` or `tts`",
    CALLS: "the project has no `voice.calls`, with `stt` and `tts` beside it",
    CHAT_APPS: "the project has no `chat_apps:` with an app",
    AGENT_EDITING: "server.agent_editors names no role that may",
    CHAT_SEARCH: "server.search_chats is off",
    **dict.fromkeys((COMPUTER, *PARTS), NO_COMPUTER)}
"""Why a feature that is switched on is still off: nothing here uses it."""


class Capability(BaseModel):
    id: str
    on: bool
    reason: str | None = None
    keep_days: float | None = None
    """How long its files are kept, where they are removed after a while."""
    steps: list[str] | None = None
    """The names a question may give as its `depth`."""
    parts: list[str] | None = None
    """What of it is on that a project has only when it asks for it."""


def _feature(name: str, features: Features) -> Capability:
    if not getattr(features, name):
        return Capability(id=name, on=False, reason="switched off in features")
    return Capability(id=name, on=True)


def _pack_files(keystone: Keystone) -> list[Capability]:
    pack = keystone.pack
    found = []
    for file, (feature, _) in PACK_FILES.items():
        reason = "no pack" if pack is None else pack.off.get(feature)
        found.append(Capability(id=f"pack.{file.removesuffix('.yaml')}", on=reason is None, reason=reason))
    return found


def _used(keystone: Keystone, config: ServerConfig) -> set[str]:
    """What the project, or an agent served here, makes use of."""
    served = served_agents(keystone, config)
    by_agent: dict[str, Callable[[str], object]] = {
        FILES: keystone.reads_files, ARTIFACTS: keystone.makes_files, REQUESTS: keystone.drafts_requests,
        STANDING: _alone(keystone).__contains__, MEMORY: keystone.remembers, KNOWLEDGE: keystone.searches_documents,
        OTHER_AGENTS: partial(works_with_others, keystone), TOGETHER: keystone.builder.works_together,
        APPS: lambda name: keystone.makes_files(name) and has_pages(keystone.artifacts),
        ADVISOR: keystone.builder.is_advised, RUBRIC: keystone.builder.is_graded,
        SOURCES: keystone.builder.compares_sources, RESEARCH: keystone.builder.researches}
    used = {feature for feature, uses in by_agent.items() if any(uses(name) for name in served)}
    seen = observing(keystone)
    parts = {part for name in served for part in keystone.builder.computer_parts(name)}
    by_project = {COMPUTER: parts, RULES: keystone.features.approvals and keystone.rules,
                  **{part: keystone.services.get(part) for part in BY_SECTION},
                  AGENT_EDITING: config.agent_editors, CHAT_SEARCH: config.search_chats, JUDGES: seen.judges,
                  DEPTH: keystone.builder.depths,
                  FEEDBACK: seen.feedback, FEEDBACK_REVIEW: _readers(keystone), SPENDING: keystone.spending}
    connectors = keystone.services.get("connectors")
    voice = keystone.services.get("voice")
    used |= {CALLS} if voice and voice.can_call else set()
    used |= {offer for offer in (MAIL, CALENDAR) if connectors and connectors.offers(offer)}
    used |= {ACCOUNTS} if connectors and connectors.providers else set()
    return used | parts | {feature for feature, there in by_project.items() if there}


def capabilities(keystone: Keystone, config: ServerConfig, principal: Principal) -> list[Capability]:
    """Every feature for this person: the app's switches, what is used here, the pack's files, the project's own
    (`Keystone.own_features`), then the roles each feature needs."""
    used, always = _used(keystone, config), partial(Capability, on=True)
    found = [always(id=CHAT), *(_feature(name, keystone.features) for name in Features.model_fields),
             always(id=COMPUTER), always(id=RULES), always(id=APPS), *_pack_files(keystone), always(id=AGENT_EDITING),
             always(id=DEPTH, steps=list(keystone.builder.depths) or None), always(id=FEEDBACK_REVIEW),
             always(id=CHAT_SEARCH), always(id=ACCOUNTS)]
    for name, off in keystone.own_features.items():
        found.append(Capability(id=name, on=(why := off(principal)) is None, reason=why))
    kept = {FILES: keystone.attachments.config.keep_days, ARTIFACTS: keystone.artifacts.config.keep_days}
    by_role = {AGENT_EDITING: config.agent_editors, FEEDBACK_REVIEW: _readers(keystone)}
    for item in found:
        item.keep_days = kept.get(item.id)
        item.parts = _parts_on(keystone, item.id) if item.on else None
        if item.id in NOT_USED and item.id not in used:
            item.on, item.reason = False, item.reason or NOT_USED[item.id]
        if item.id in (MEMORY, FOLDER) and not keystone.memory.knows(principal):
            item.on, item.reason = False, item.reason or "nobody is signed in"
        if item.id == ACCOUNTS and item.on and not own_accounts(keystone, {f.id for f in found if f.on}):
            item.on, item.reason = False, "none that can be connected here is on for you"
        for roles in (by_role.get(item.id), config.feature_roles.get(item.id)):
            if item.on and roles and not set(roles) & principal.roles:
                item.on, item.reason = False, f"needs the role {' or '.join(roles)}"
    return found


def _parts_on(keystone: Keystone, feature: str) -> list[str] | None:
    """The optional parts of a feature that are on here, for a client to show or hide."""
    if feature == STANDING and (standing := keystone.services.get(STANDING)) is not None:
        there = {"try": standing.config.try_run, "fewer": standing.config.fewer, "webhook": standing.config.webhooks,
                 "updates": standing.feeds}
    elif feature == OWN_AGENTS:
        there = {"team": keystone.services[OWN_AGENTS].config.team}
    elif feature == RULES:
        there = {"from_chat": keystone.rules.config.from_chat}
    else:
        return None
    return [name for name, on in there.items() if on]


def own_accounts(keystone: Keystone, on: Collection[str]) -> list[str]:
    """The kinds of account somebody may connect who has these features: a mailbox needs `mail`. What an MCP server
    offers is no feature of ours; who may use it is for the agent that has it."""
    providers = keystone.services["connectors"].providers if "connectors" in keystone.services else {}
    return [name for name, one in providers.items() if any(o == "tools" or o in on for o in one.offers)]


def features_on(keystone: Keystone, config: ServerConfig, principal: Principal) -> set[str]:
    """The ids of what this person may use now."""
    return {c.id for c in capabilities(keystone, config, principal) if c.on}


def _readers(keystone: Keystone) -> list[str]:
    """The roles that may read what others said of their answers."""
    feedback = observing(keystone).feedback if keystone.features.feedback else None
    return feedback.readers if feedback is not None else []


def _alone(keystone: Keystone) -> list[str]:
    """The agents that may work by themselves."""
    standing = keystone.services.get("standing")
    return standing.entries() if standing is not None else []


def require(app: FastAPI, feature: str, principal: Principal) -> None:
    """403 with the reason when `feature` is off for this person."""
    found = {c.id: c for c in capabilities(app.state.keystone, app.state.config, principal)}
    item = found.get(feature)
    if item is None or not item.on:
        reason = item.reason if item else "unknown feature"
        raise Refused(403, "feature.off", reason or "", feature=feature)


def requires(feature: str) -> Callable[..., Awaitable[Principal]]:
    """A route dependency: the caller, once `feature` is on for them (`require`), with what the server keeps open
    and the agents as they stand now."""

    async def check(request: Request, principal: Person) -> Principal:
        await request.app.state.keystone.refresh()
        require(request.app, feature, principal)
        return principal

    return check
