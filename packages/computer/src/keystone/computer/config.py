"""`computer:` in keystone.yaml: the machine that agents with `computer:` of their own work on, and what they may do
there. Without the section, or without an agent that asks for it, there is no computer."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from keystone.core.containers import DockerConfig
from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict

IMAGE = "keystone-computer:2"


class ContainerConfig(DockerConfig):
    """A desktop in a container of this machine."""

    image: str = Field(default=IMAGE, description="made by `keystone computer build`, or your own made from it")
    cpus: float = Field(default=2, gt=0, description="processor cores")
    memory_mb: int = Field(default=4_096, ge=1_024, description="memory; a browser needs one or two thousand")
    processes: int = Field(default=1_024, ge=256, description="processes and threads")


Server = Annotated[str, StringConstraints(pattern=r"^(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9][\w.-]*)(:\d{1,5})?$")]


class SshConfig(Strict):
    """Servers of your own, made ready with the script that `keystone computer setup` prints."""

    servers: list[Server] = Field(default_factory=list, description=(
        "`host`, `host:port`, or a name from ~/.ssh/config. Each becomes the computer of one person, and stays it"))
    shared: bool = Field(default=False, description=(
        "everybody works on the first server together, with the same files and sign-ins: for one person, or a team"))
    user: str = Field(default="keystone", description="the account that commands run as")
    browser_user: str = Field(default="keystone-browser", description=(
        "the account that has the browser and the screen. The same one as `user` lets commands read the sign-ins"))
    key: str | None = Field(default=None, description="path of the private key (default: what `ssh` would use)")
    known_hosts: str | None = Field(default=None, description=(
        "file with the servers' own keys (default: ~/.ssh/known_hosts). A server that is not in it is refused"))
    program: str = Field(default="ssh", description="the OpenSSH client")


class ReadyConfig(Strict):
    """Computers you start yourself, with the file that `keystone computer compose` prints."""

    folder: str = Field(default="/run/computers", pattern=r"^/", description=(
        "where this service sees the folders it shares with them: one for each computer"))


class ComputerConfig(Strict):
    machine: Literal["docker", "ssh", "ready"] | ImplSpec = Field(default="docker", description=(
        "`docker`: a container of its own for each person, which we start; `ssh`: servers you give; `ready`: "
        "containers you start with compose, which we give to one person after another, so that this service needs no "
        "rights on Docker; or your own `Machine`"))
    docker: ContainerConfig = Field(default_factory=ContainerConfig, description="how the container is run")
    ssh: SshConfig = Field(default_factory=SshConfig, description="the servers you give")
    ready: ReadyConfig = Field(default_factory=ReadyConfig, description="where those are that stand ready")
    desktop: bool = Field(default=False, description=(
        "the person finds a dock on the screen with the browser, the files and a terminal, also before an agent has "
        "opened anything"))
    per: Literal["person", "chat"] = Field(default="person", description=(
        "`person`: one that stays, with its files and sign-ins, for all chats of a person; `chat`: a new one for each "
        "chat. Somebody who hasn't said who they are always gets one for the chat"))
    name: str | None = Field(default=None, description=(
        "what these computers are found by again (default: the project's folder). Give one if the project may move, as "
        "it does when each release has a folder of its own: else everybody starts with a new computer"))
    folder: str = Field(default="var/computers", description="where the way to the network of each container lies")
    screen: str = Field(default="1280x800", pattern=r"^\d{3,4}x\d{3,4}$", description="width x height in pixels")
    internet: bool = Field(default=True, description="false: the computer reaches nothing")
    sites: list[str] = Field(default_factory=list, description=(
        "the only sites it reaches, with their subdomains (default: any on the public internet)"))
    terminal_sites: list[str] = Field(default_factory=list, description=(
        "the only sites commands of the terminal reach, with their subdomains (default: none). A command can send "
        "whatever it likes there, and nobody sees it, so name no site that takes uploads from strangers. For `pip "
        "install`: pypi.org and files.pythonhosted.org"))
    allow_networks: list[str] = Field(default_factory=list, description=(
        "networks of your own it may reach too, such as 10.2.0.0/16; every other private address is refused"))
    act_on: list[str] = Field(default_factory=list, description=(
        "sites where agents type and click without asking the person first"))
    confirm: Literal["site", "never"] = Field(default="site", description=(
        "`site`: the person is asked once per chat for each site before an agent types or clicks there"))
    always_ask: list[str] = Field(
        default_factory=lambda: ["buy", "pay", "order", "purchase", "checkout", "subscribe", "book", "send", "submit",
                                 "post", "publish", "delete", "remove", "confirm", "sign", "transfer"], description=(
            "words in the name of a button or link that wait for the person's yes each time, on every site; add those "
            "of the languages your people use"))
    captchas: Literal["person", "ask", "agent"] = Field(default="person", description=(
        "what asks for a human on a page: `person` does it, with the computer handed over; `ask`: the agent may try "
        "once the person says so; `agent`: it tries by itself, and hands over when it doesn't get through. Some sites "
        "forbid that and close accounts for it"))
    own_choices: bool = Field(default=False, description=(
        "each person sets for their own agents who deals with captchas, on which more sites they may type and click "
        "without asking, and which sites they leave alone. It needs `preferences:`; `captchas` here is then what "
        "counts until they choose"))
    signs_in: Literal["form", "person", "never"] = Field(default="form", description=(
        "how a person gives a password or a code: `form`: they type it into your app, and it goes past the agent into "
        "the page; `person`: they take the computer in hand and type it into the page itself; `never`: "
        "what needs a sign-in is left alone, and nobody is asked for one"))
    pages: int = Field(default=40, ge=1, description="addresses one question may open")
    page_chars: int = Field(default=16_000, ge=2_000, description="of a page, what an agent sees at once")
    command_s: int = Field(default=300, ge=5, description="the longest a command of the terminal may take")
    idle_minutes: float = Field(default=30, gt=0, description="unused for so long, it is stopped; its files stay")
    most: int = Field(default=8, ge=1, description="computers running at once on this server")

    @model_validator(mode="after")
    def _ready_can_do_it(self) -> Self:
        if self.machine == "ready" and self.terminal_sites:
            raise ValueError("commands on a computer that stands ready reach no network: `terminal_sites` is for "
                             "`machine: docker`")
        return self

    @model_validator(mode="after")
    def _ssh_can_do_it(self) -> Self:
        if self.machine != "ssh":
            if self.ssh.model_fields_set:
                raise ValueError("`ssh:` is for `machine: ssh`")
            return self
        if not self.ssh.servers:
            raise ValueError("name at least one server: `ssh: {servers: [...]}`")
        if self.per == "chat":
            raise ValueError("a server stays one person's: `per: chat` needs `machine: docker`")
        if not self.internet or "terminal_sites" in self.model_fields_set:
            raise ValueError("commands on a server you give use its own network: close it there, with its firewall, "
                             "not with `internet` or `terminal_sites`")
        return self

    @property
    def size(self) -> tuple[int, int]:
        width, _, height = self.screen.partition("x")
        return int(width), int(height)


@dataclass(frozen=True)
class OwnChoices:
    """What a person set for the browser of their agents (`own_choices`)."""

    captchas: Literal["person", "ask", "agent"]
    trusted: Sequence[str] = ()
    closed: Sequence[str] = ()

    def over(self, config: ComputerConfig) -> ComputerConfig:
        return config.model_copy(update={"captchas": self.captchas, "act_on": [*config.act_on, *self.trusted]})


OWN_CHOICES = "computer_choices"
"""The service of a run that holds them."""
