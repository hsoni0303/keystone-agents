"""`server:` in keystone.yaml: where the server listens, which agents it serves, and who may call it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import Field, SecretStr, model_validator

from keystone.core.errors import ConfigError
from keystone.core.plugins import ImplSpec
from keystone.core.settings import Off
from keystone.core.strict import Strict
from keystone.server.errors import Refused

if TYPE_CHECKING:
    from keystone.agents import Keystone


class Limits(Strict):

    requests_per_minute: int | None = Field(default=None, gt=0, description=(
        "requests a person may send in a minute, all at once or spread (default: any number)"))
    runs_at_once: int | None = Field(default=None, gt=0, description=(
        "questions of one person that are worked on at the same time, in all their chats (default: any number)"))
    kept_for_person: int = Field(default=0, ge=0, description=(
        "of these, places that threads opened by an agent never take, so that the person can always ask (they wait "
        "for a place meanwhile)"))

    @model_validator(mode="after")
    def _some_left(self) -> Limits:
        if self.kept_for_person and self.kept_for_person >= (self.runs_at_once or 0):
            raise ValueError("`kept_for_person` must be less than `runs_at_once`")
        return self


class PagesConfig(Strict):

    url: str | None = Field(default=None, pattern=r"^https?://[^/?#]+$", description=(
        "address of another host that leads to this server too, such as https://pages.example.org: small web apps are "
        "then shown there and nowhere else (default: this server's own)"))
    framed_by: list[str] | None = Field(default=None, description=(
        "web origins that may show them in a frame (default: this server's own and `server.cors_origins`; none of "
        "them: only a tab of their own shows them)"))
    seconds: float = Field(default=120, gt=0, le=3600, description=(
        "how long the address of a page opens it; the app asks for a new one each time"))
    key: SecretStr | None = Field(default=None, min_length=32, description=(
        "signs those addresses, as env:NAME: needed where several servers answer (default: made anew at each start)"))


class ServerConfig(Strict):

    host: str = Field(default="127.0.0.1", description="address it listens on")
    port: int = Field(default=8000, description="port it listens on")
    agents: list[str] | None = Field(default=None, description="agents served over AG-UI (default: the entry agents)")
    auth: Literal["dev"] | ImplSpec = Field(
        default="dev", description="`dev` (who you say you are: never in production) or `{impl: pkg.mod:Provider}`")
    cors_origins: list[str] = Field(default_factory=list, description=(
        "web origins that may call it from a browser; `*` is any, which then can't send the person's cookies"))
    feature_roles: dict[str, list[str]] = Field(
        default_factory=dict, description="feature id → roles that may use it (any one is enough); unlisted: all")
    agent_editors: list[str] = Field(default_factory=list, description=(
        "roles that may read, change and roll back agents while the server runs (none: nobody may)"))
    max_request_bytes: int | None = Field(
        default=None, gt=0, description="size of one request (default: room for the largest file a chat may take)")
    max_question_chars: int = Field(
        default=20_000, gt=0, description="length of one question; a longer one is refused, never cut")
    title_model: Annotated[str | None, Off] = Field(default=None, description=(
        "the model that names chats, from their first questions (default: the default model); `off`: a chat is called "
        "by its first question"))
    search_chats: bool = Field(default=False, description=(
        "people can find their chats by what was said in them; questions and answers are kept once more for it"))
    routes: list[str] = Field(default_factory=list, description=(
        "routes of your own on this server: import paths of functions that take the app and the Keystone"))
    limits: Limits = Field(default_factory=Limits, description=(
        "what one person may ask of the server; with a database, of all servers together"))
    pages: PagesConfig = Field(default_factory=PagesConfig, description="how small web apps made in a chat are shown")
    max_queued: int = Field(default=20, gt=0, description="questions that may wait on one thread")
    docs: bool = Field(default=True, description="serve the API's own pages, /docs and /openapi.json")
    keep_runs_seconds: float = Field(default=600.0, gt=0, description="how long a finished run can be re-attached")
    keepalive_seconds: float = Field(default=15.0, gt=0, description="SSE keepalive comment when a run is quiet")
    stop_seconds: float = Field(default=30.0, ge=0, description="how long runs may still work once the server is "
                                "told to stop; new ones are refused meanwhile")
    take_over_seconds: float = Field(default=30.0, gt=0, description="with a database: a server silent for so long "
                                     "counts as gone, and another one goes on with its runs")
    interrupt_outcome: bool = Field(
        default=False, description="end a paused run with AG-UI's structured interrupt outcome (clients that "
        "resume with `RunAgentInput.resume`); off, the pause is the `on_interrupt` event that older clients read")


def served_agents(keystone: Keystone, config: ServerConfig) -> list[str]:
    """The agents people may talk to, by name."""
    names = config.agents or keystone.entry or [keystone.agent().name]
    unknown = [n for n in names if n not in keystone.agents]
    if unknown:
        raise ConfigError(f"server.agents names unknown agents: {', '.join(unknown)}",
                          fix=f"use some of: {', '.join(sorted(keystone.agents))}")
    return names


def one_of(served: list[str], agent: str | None) -> str:
    """The agent asked for, once it is served here; the first one when none is named."""
    if agent is not None and agent not in served:
        raise Refused(404, "agent.not_found", f"no agent '{agent}' is served here")
    return agent or served[0]


def server_config(keystone: Keystone) -> ServerConfig:
    project = keystone.project
    found = project.section("server") if project is not None else None
    return found if isinstance(found, ServerConfig) else ServerConfig()
