"""`mcp:` in keystone.yaml: the MCP servers agents connect to, by name. An agent names one with
`mcp: {server, scopes}` and sees only those scopes' tools.

What a server says about its own tools counts only when you trust it, as the MCP specification asks. From any other
server, every tool call waits for the person's approval unless you list the tool under `reads`, what comes back is
fenced as outside content, and the person's token is not sent.

```yaml
mcp:
  shop: {url: http://localhost:8080/mcp, trusted: true}        # your own server
  tracker:                                                     # someone else's
    url: https://tracker.example/mcp
    headers: {Authorization: env:TRACKER_TOKEN}                # a token issued for this server
    reads: [search_issues, "get_*"]                            # tools you checked only read
  wiki:                                                        # someone else's, where each person has an account
    url: https://wiki.example/mcp
    sign_in: {}
  repository:                                                  # a program this server starts
    command: uvx
    args: ["mcp-server-git==2026.12.18", --repository, .]
    reads: ["git_status", "git_log", "git_diff*"]
```

A program runs with the rights of the server that starts it, and is the same for everybody: it isn't told who asks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator

from keystone.core.strict import Strict


class KeepConfig(Strict):
    """Keep reads on disk between questions, for a server whose data changes only when it is loaded."""

    changes_with: str = Field(description="the tool whose answer changes when the data does (its load times, a "
                                          "version); asked once per question")
    fields: list[str] = Field(default_factory=list, description="which fields of that answer count (default: all of "
                                                                "it, so leave out what changes at every call)")
    tools: list[str] = Field(default_factory=lambda: ["*"], description="names or patterns of the tools to keep: only "
                             "those over loaded data, none over what people change during the day")
    shared: bool = Field(default=False, description="people with the same scopes and roles get each other's reads; "
                                                    "only when the server shows such people the same rows")
    dir: str = Field(default="var/reads", description="folder for them, relative to the project")
    max_mb: float = Field(default=500, gt=0, description="the least recently used go first")
    days: float = Field(default=7, gt=0, description="one not used for this long goes")
    wait_s: float = Field(default=60, gt=0, description="how long to wait for another question reading the same")


class SignInConfig(Strict):
    """Each person signs in with their own account, at the page the server names. Empty is enough for a server that
    lets apps register themselves."""

    client_id: str | None = Field(default=None, description=(
        "this app as you registered it with the server's sign-in service; or the https address of a page of yours that "
        "describes the app (a client ID metadata document). Default: the app registers itself, where that is allowed"))
    client_secret: SecretStr | None = Field(default=None, description="its secret, if it got one: env:NAME")
    client_name: str = Field(default="keystone", description="what people read on the sign-in page, when the app "
                                                             "registers itself")
    scopes: list[str] = Field(default_factory=list, description="the rights to ask for (default: those the "
                                                                    "server names)")
    issuer: str | None = Field(default=None, description=(
        "the address of the only sign-in service to accept; needed for one on a private network (default: the one the "
        "server names)"))


OF_AN_ADDRESS = {"transport", "headers", "partition", "person_token", "sign_in"}
OF_A_PROGRAM = {"args", "env", "cwd"}


class McpServerConfig(Strict):
    url: str = Field(default="", description="the server's address; or name a `command`")
    command: str | None = Field(default=None, description="a program to start instead, which is spoken to over its "
                                                          "input and output. Each question has one of its own")
    args: list[str] = Field(default_factory=list, description="what the program is started with")
    env: dict[str, str] = Field(default_factory=dict, description=(
        "variables for the program. Of this server's own it gets only PATH, HOME and the like, so name here what it "
        "needs, as env:NAME"))
    cwd: Path | None = Field(default=None, description="the folder the program runs in (default: the project's)")
    transport: Literal["streamable_http", "sse"] = Field(default="streamable_http", description="how it is spoken to")
    trusted: bool = Field(default=False, description="your own server: believe what it says about its tools, and what "
                                                     "it returns is your own data")
    reads: list[str] = Field(default_factory=list, description="tools that only read, so they run without approval "
                                                               "(names or patterns such as get_*)")
    person_token: bool | None = Field(default=None, description="send the person's own token as `Authorization: "
                                                                "Bearer` on each call (default: to trusted servers)")
    trace: bool | None = Field(default=None, description="send the running trace's id (W3C `traceparent`) with each "
                                                         "call, so that what the server does is seen in the same trace "
                                                         "(default: to trusted servers)")
    partition: str | None = Field(default=None, description="the tenant, region or store these calls are fixed to")
    headers: dict[str, str] = Field(default_factory=dict, description="sent with every request")
    sign_in: SignInConfig | None = Field(default=None, description="each person uses the server with an account of "
                                         "their own, which they connect in your app")
    timeout: float = Field(default=30.0, description="seconds for one call, and for a program to start")
    whole_lists: bool = Field(default=True, description="read a list that comes in pages to its end, when the tool "
                                                        "says how it pages (servers made with keystone do)")
    max_rows: int = Field(default=10_000, ge=1, description="the most rows one such list is read to")
    once: bool = Field(default=True, description="make the same read once per question, whoever in the team asks (for "
                                                 "trusted servers that describe their tools)")
    keep: KeepConfig | None = Field(default=None, description="keep reads between questions until the data changes "
                                                              "(for trusted servers that describe their tools)")
    max_parallel: int = Field(default=8, ge=1, description="calls under way at the server at once")

    @model_validator(mode="after")
    def _one_way_there(self) -> McpServerConfig:
        if bool(self.url) == bool(self.command):
            raise ValueError("name either the `url` of the server or the `command` that starts it")
        misplaced = (OF_AN_ADDRESS if self.command else OF_A_PROGRAM) & self.model_fields_set
        if misplaced:
            raise ValueError(f"{', '.join(f'`{name}`' for name in sorted(misplaced))}: only for a server with a "
                             f"`{'url' if self.command else 'command'}`")
        return self

    @model_validator(mode="after")
    def _trusted(self) -> McpServerConfig:
        if self.keep is not None and not self.trusted:
            raise ValueError("`keep` is for a server you trust: set `trusted: true`, or leave it out")
        if self.sign_in is not None and (self.person_token or "authorization" in map(str.lower, self.headers)):
            raise ValueError("`sign_in` brings each person's own token: leave out `person_token` and the "
                             "`Authorization` header")
        return self

    @property
    def sends_token(self) -> bool:
        if self.sign_in is not None or self.command:
            return False
        return self.trusted if self.person_token is None else self.person_token

    @property
    def sends_trace(self) -> bool:
        """Not to others by default: by one id they could tell which calls belong to the same question, and nobody
        here sees what they trace."""
        return self.trusted if self.trace is None else self.trace


McpSection = dict[str, McpServerConfig]
