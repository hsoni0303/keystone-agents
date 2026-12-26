"""`keystone sandbox` and `keystone computer`: the images that code written by a model, and an agent's own computer,
run in."""

from __future__ import annotations

import subprocess
from collections import Counter
from importlib.resources import as_file, files
from typing import Annotated

import typer

from keystone.cli.check import ProjectOption, said_plainly
from keystone.computer.config import IMAGE, ComputerConfig
from keystone.computer.ready import compose
from keystone.core.project import load_project
from keystone.core.shell import SandboxError
from keystone.sandbox.config import CODE_IMAGE, SandboxConfig
from keystone.sandbox.owner import containers, is_gone, project_id
from keystone.sandbox.places import Place

sandbox = typer.Typer(help="The sandbox that code written by a model runs in.", no_args_is_help=True)
computer = typer.Typer(help="The computer that agents with `computer:` use.", no_args_is_help=True)

Binary = Annotated[str, typer.Option(help="`docker`, or `podman`")]


def _build(package: str, image: str, binary: str) -> None:
    with as_file(files(package).joinpath("image")) as folder:
        try:
            done = subprocess.run([binary, "build", "--tag", image, str(folder)], check=False)  # noqa: S603
        except FileNotFoundError:
            typer.echo(f"'{binary}' is not installed here: install Docker, or use --binary podman", err=True)
            raise typer.Exit(1) from None
    raise typer.Exit(done.returncode)


@sandbox.command("build")
def build(image: Annotated[str, typer.Option(help="Name for the image (sandbox.images.code)")] = CODE_IMAGE,
          binary: Binary = "docker") -> None:
    """Build the image on this machine (it fetches Python and the data packages, each checked against its hash)."""
    _build("keystone.sandbox", image, binary)


@sandbox.command("status")
def status(project: ProjectOption = None) -> None:
    """Every place sandboxes run in: whether it works, and how many are there. What a server itself knows (which stand
    ready, which place it leaves out) its own `data_tasks.state()` says."""
    with said_plainly():
        loaded = load_project(project)
        config: SandboxConfig = loaded.section("sandbox")
    places = [Place(given, config, project_id(loaded.root)) for given in config.placed()]
    works = [_told(place) for place in places]
    if not all(works):
        raise typer.Exit(1)


def _told(place: Place) -> bool:
    if place.backend != "docker":
        typer.echo(f"{place.name}: a backend of your own, which can't be asked")
        return True
    at = f"Docker at {place.docker.host}" if place.docker.host else "Docker on this machine"
    try:
        there, missing = containers(place.docker), place.missing()
    except SandboxError as exc:
        typer.echo(f"{place.name}: can't be used. {at}: {exc.message}")
        return False
    if missing:
        typer.echo(f"{place.name}: can't be used. {at} has no image {', '.join(missing)}: build it there with "
                   "`keystone sandbox build`")
    else:
        typer.echo(f"{place.name}: works. {at}; each server may have {place.most} at once")
    ours = Counter(one.server for one in there if one.project == place.project)
    for server, count in ours.items():
        typer.echo(f"  {count} of this project's server {server}{', which is gone' if is_gone(server) else ''}")
    typer.echo(f"  {len(there) - ours.total()} of other projects")
    return not missing


@computer.command("build")
def build_computer(image: Annotated[str, typer.Option(help="Name for the image (computer.docker.image)")] = IMAGE,
                   binary: Binary = "docker") -> None:
    """Build the image on this machine: a small Linux desktop with a browser (about 2 GB to fetch)."""
    _build("keystone.computer", image, binary)


@computer.command("compose")
def compose_computers(project: ProjectOption = None,
                      places: Annotated[int, typer.Option(min=1, help="Computers that stand ready")] = 2) -> None:
    """Print the compose file for computers that stand ready (`computer: {machine: ready}`), as the project's
    `computer:` section describes them."""
    with said_plainly():
        config: ComputerConfig = load_project(project).section("computer")
    typer.echo(compose(config, places), nl=False)


@computer.command("setup")
def setup() -> None:
    """Print the script that makes a server of yours ready for an agent (Debian or Ubuntu; run it there as root)."""
    image = files("keystone.computer").joinpath("image")
    pinned = image.joinpath("requirements.txt").read_text()
    script = image.joinpath("install.sh").read_text()
    here = 'here=$(cd "$(dirname "$0")" && pwd)\n'
    typer.echo(script.replace(
        here, f"here=$(mktemp -d)\ncat > \"$here/requirements.txt\" <<'END'\n{pinned}END\n"), nl=False)
