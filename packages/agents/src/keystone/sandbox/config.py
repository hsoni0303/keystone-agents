"""`sandbox:` in keystone.yaml: where code a model wrote runs, and what it may use there."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, model_validator

from keystone.core.plugins import ImplSpec
from keystone.core.strict import Strict

CODE_IMAGE = "keystone-sandbox-code:1"
ROLE, FILES = "code", "files"
"""The names, under `images` and `profiles`, of a data task's sandbox and of the one an agent keeps its files in."""


class Profile(Strict):
    """What one sandbox may use. It ends by itself after `timeout_s`, whatever happens to the server."""

    cpus: float = Field(default=2, gt=0, description="processor cores")
    memory_mb: int = Field(default=4_096, ge=128, description="memory")
    disk_mb: int = Field(default=1_024, ge=16, description="its working folder; held in memory, so part of memory_mb")
    processes: int = Field(default=512, ge=64, description="threads count too; the HiGHS solver starts one for every "
                           "two cores of the machine")
    timeout_s: int = Field(default=1_800, ge=10, description="a data task is told to hand in when three quarters of "
                           "it are gone, and starts no step after nine tenths")


class DockerConfig(Strict):
    binary: str = Field(default="docker", description="`docker`, or `podman`")
    runtime: str | None = Field(default=None, description="`runsc` (gVisor) puts a second kernel between the code and "
                                "the host: use it when people outside your team can reach the agent")

    def program(self) -> list[str]:
        """How the program is called so that it works on the machine the containers run on."""
        return [self.binary]


class SandboxDocker(DockerConfig):
    host: str | None = Field(default=None, description="another machine's Docker, as `docker --host` takes it "
                             "(`ssh://me@machine`, `tcp://machine:2376`); the images must be there. Default: ours")

    def program(self) -> list[str]:
        if self.host is None:
            return super().program()
        return [self.binary, "--url" if "podman" in self.binary else "--host", self.host]


class DataTaskConfig(Strict):
    model: str | None = Field(default=None, description="the model that writes the code (default: the agent's own)")
    force_tool: bool = Field(default=True, description="make the model call the code tool in every reply; a model "
                             "that refuses to be made to is only asked to")
    max_steps: int = Field(default=60, ge=1, description="a stop for a model that goes round in circles: a task takes "
                           "a few, and its time (the profile's `timeout_s`) is what limits it")
    step_s: int = Field(default=120, ge=1, description="time for one step's code")
    max_output_chars: int = Field(default=8_000, ge=500, description="what one step may print; more is refused")
    max_pages: int = Field(default=200, ge=1, description="pages of one list that `fetch` reads before it stops")
    max_rows: int = Field(default=20_000, ge=1, description="rows a task may return")


class PlaceConfig(Strict):
    """One of several places sandboxes run in."""

    name: str = Field(min_length=1, description="what it is called in events and in `keystone sandbox status`")
    backend: Literal["docker"] | ImplSpec | None = Field(default=None, description="default: `sandbox.backend`")
    docker: SandboxDocker | None = Field(default=None, description="default: `sandbox.docker`")
    max_running: int | None = Field(default=None, ge=1, description="sandboxes at once of this server there "
                                    "(default: `sandbox.max_running`)")


class SandboxConfig(Strict):
    backend: Literal["docker"] | ImplSpec = Field(default="docker", description="where sandboxes run")
    docker: SandboxDocker = Field(default_factory=SandboxDocker, description="how Docker runs them")
    places: list[PlaceConfig] = Field(default_factory=list, description=(
        "several places instead of one: work goes to the one with most room, and to the others while one fails"))
    ready: int = Field(default=0, ge=0, description=(
        "sandboxes kept started for data tasks, so that none waits for one. Each is used once; they count in "
        "`max_running`, and each takes about 60 MB of memory while it waits"))
    images: dict[str, str] = Field(default_factory=lambda: {"code": CODE_IMAGE}, description="the image of each role")
    profiles: dict[str, Profile] = Field(default_factory=lambda: {"code": Profile()}, description=(
        "what each role's sandbox may use"))
    max_running: int = Field(default=16, ge=1, description="sandboxes at once of this server")
    keep_files: bool = Field(default=True, description=(
        "keep a copy of the files an agent has in its sandbox (`filesystem: sandbox`), and put it into the next one "
        "when that one ends or fails"))
    keep_mb: int = Field(default=50, ge=1, le=200, description="the largest copy kept of one chat's files, packed")
    dir: str = Field(default="var/sandboxes", description="folder for those copies, relative to the project")
    data_task: DataTaskConfig = Field(default_factory=DataTaskConfig, description=(
        "data tasks: a question answered by a program"))

    @model_validator(mode="after")
    def _named_once(self) -> Self:
        names = [place.name for place in self.places]
        if twice := sorted({name for name in names if names.count(name) > 1}):
            raise ValueError(f"two places are called '{twice[0]}'")
        return self

    def placed(self) -> list[PlaceConfig]:
        """The places there are; without `places`, the one."""
        return self.places or [PlaceConfig(name="here")]

    def image(self, role: str) -> str:
        return self.images.get(role) or CODE_IMAGE

    def profile(self, role: str) -> Profile:
        return self.profiles.get(role) or Profile()
