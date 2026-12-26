"""Computers that stand ready: each is given to one person, once in its life, and what ran in it is gone after that."""

import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from keystone.computer.config import ComputerConfig
from keystone.computer.image import place
from keystone.computer.machine import ComputerError, ComputerRefusedError
from keystone.computer.ready import FULL, ReadyMachine, compose


@pytest.fixture
def folder() -> Iterator[Path]:
    made = Path(tempfile.mkdtemp(dir="/tmp"))  # the path of a socket may have 100 letters only
    yield made
    shutil.rmtree(made, ignore_errors=True)


class Container:
    """What a container's first process says to us; a new life begins when it is given back."""

    def __init__(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        self.lives, self.taken, self.held = 1, False, socket.socket()
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(folder / place.SOCKET.name))
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while True:
            try:
                line, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.answer, args=(line,), daemon=True).start()

    def answer(self, line: socket.socket) -> None:
        asked = json.loads(line.recv(4096))
        born = f"life{self.lives}"
        if asked["do"] == "run":
            wrong = asked["born"] != born
            said = {"error": "it is another one by now"} if wrong else {"born": born}
            line.sendall(json.dumps(said).encode() + b"\n")
            if not wrong:
                line.sendall(place.HEAD.pack(place.OUTPUT, 5) + b"done\n" + place.HEAD.pack(place.ENDED, 4) + bytes(4))
            line.close()
        elif self.taken:
            line.sendall(b'{"error": "it is taken"}\n')
            line.close()
        else:
            self.taken, self.held = True, line
            line.sendall(json.dumps({"born": born}).encode() + b"\n")
            line.recv(1)
            self.lives, self.taken = self.lives + 1, False
            line.close()


@pytest.fixture
def parts(folder: Path) -> Iterator[list[Container]]:
    made = [Container(folder / "1" / name) for name in ("commands", "browser")]
    yield made
    for part in made:
        part.server.close()


@pytest.fixture
def config(parts: list[Container], folder: Path) -> ComputerConfig:
    return ComputerConfig.model_validate({"machine": "ready", "ready": {"folder": str(folder)}})


def test_one_computer_goes_to_one_person(config: ComputerConfig, folder: Path) -> None:
    ana, ben = (ReadyMachine(who, config, folder / f"{who}-net") for who in ("ana", "ben"))
    ana.start()
    assert ana.execute("anything").output.strip() == "done"
    with pytest.raises(ComputerRefusedError, match=FULL):
        ben.start()
    first = ana.life
    ana.stop()
    ben.start()
    assert ben.life != first
    ben.stop()


def test_a_computer_stays_the_persons_until_it_ends(
        parts: list[Container], config: ComputerConfig, folder: Path) -> None:
    commands = parts[0]
    ana = ReadyMachine("ana", config, folder / "net")
    ana.start()
    first = ana.life
    ana.start()  # as each tool call does
    assert ana.life == first
    commands.held.shutdown(socket.SHUT_RDWR)  # the container ends by itself
    ana.start()
    assert ana.life != first
    ana.stop()


def test_a_command_never_reaches_the_next_persons_container(config: ComputerConfig, folder: Path) -> None:
    ana, ben = (ReadyMachine(who, config, folder / f"{who}-net") for who in ("ana", "ben"))
    ana.start()
    late = ana.on_it(["cat", "letter.txt"])
    ana.stop()
    ben.start()
    done = subprocess.run(late, capture_output=True, text=True, timeout=20, check=False)
    assert done.returncode == place.REFUSED
    assert "another one" in done.stderr
    ben.stop()
    with pytest.raises(ComputerError):
        ana.on_it(["ls"])


def test_the_compose_file_opens_no_way_out() -> None:
    config = ComputerConfig.model_validate({"machine": "ready", "docker": {"memory_mb": 1024}})
    made = compose(config, 2)
    assert not re.search(r"<[A-Z_]+>", made)
    services = yaml.safe_load(made)["services"]
    assert sorted(services) == ["browser-1", "browser-2", "commands-1", "commands-2"]
    for name, one in services.items():
        assert (one["network_mode"], one["read_only"], one["cap_drop"]) == ("none", True, ["ALL"])
        assert one["user"].split(":")[0] != "0"
        assert "privileged" not in one
        assert not any("docker.sock" in v or v.startswith("/") for v in one["volumes"])
        assert any(v.startswith("net-") for v in one["volumes"]) is name.startswith("browser")
    assert services["browser-1"]["environment"]["KEYSTONE_DESKTOP"] == ""
    assert not set(services["commands-1"]["volumes"]) & set(services["commands-2"]["volumes"])


def test_a_terminal_that_has_no_network_is_promised_no_site() -> None:
    with pytest.raises(ValidationError, match="terminal_sites"):
        ComputerConfig.model_validate({"machine": "ready", "terminal_sites": ["pypi.org"]})


@pytest.mark.skipif(sys.platform != "linux", reason="the containers are Linux")
def test_a_place_is_given_once_and_ends_what_runs_there(folder: Path) -> None:
    there = folder / "place.sock"
    first = subprocess.Popen([sys.executable, "-I", str(place.__file__), "serve"],
                             env={"KEYSTONE_PLACE": str(there), "KEYSTONE_WORK": str(folder / "work"),
                                  "PATH": "/usr/bin:/bin"})
    try:
        while not there.exists():
            assert first.poll() is None

        def ask(what: dict[str, str]) -> tuple[socket.socket, dict[str, str]]:
            line = socket.socket(socket.AF_UNIX)
            line.connect(str(there))
            line.sendall(json.dumps(what).encode() + b"\n")
            return line, json.loads(line.recv(4096))

        held, said = ask({"do": "take"})
        assert "error" in ask({"do": "take"})[1]

        def run(born: str, command: str) -> subprocess.CompletedProcess[str]:
            on = [sys.executable, "-I", str(place.__file__), "on", str(there), born]
            return subprocess.run([*on, "sh", "-c", command], input="given", capture_output=True, text=True, timeout=20,
                                  check=False)

        done = run(said["born"], "cat; echo wrong >&2; exit 3")
        assert (done.stdout, done.stderr, done.returncode) == ("given", "wrong\n", 3)
        assert run("older", "echo no").returncode == place.REFUSED
        held.close()
        assert first.wait(10) == 0
    finally:
        first.kill()
