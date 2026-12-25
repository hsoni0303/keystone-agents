"""A place reached by running a program on this machine (`docker exec`, `ssh`): its commands and files, as a Deep Agents
sandbox."""

from __future__ import annotations

import subprocess
import threading
from abc import abstractmethod
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import PurePosixPath

from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse, FileUploadResponse
from deepagents.backends.sandbox import BaseSandbox

from keystone.core.errors import KeystoneError

MAX_OUTPUT = 1_000_000
MAX_FILE = 200_000_000
GRACE_S = 15
MOST_AT_ONCE = 8


class SandboxError(KeystoneError):
    code = "sandbox.failed"


class ShellSandbox(BaseSandbox):
    longest_s: int = 1_800
    """For a command given no time of its own."""

    @abstractmethod
    def on_it(self, command: list[str], *, given: bool = False) -> list[str]:
        """What to run here so that `command` runs there. `given`: it reads what we send."""

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        """Run a shell command there; stopped after `timeout` seconds."""
        seconds = timeout or self.longest_s
        code, out = self.said(self.on_it(["timeout", "--kill-after=2", str(seconds), "sh", "-c", command]),
                              timeout=seconds + GRACE_S)
        return ExecuteResponse(output=out[:MAX_OUTPUT], exit_code=code, truncated=len(out) > MAX_OUTPUT)

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        """Several go side by side: each needs a program of its own, and most of its time is the start of that."""
        if len(files) == 1:
            return [self._upload(*files[0])]
        with ThreadPoolExecutor(MOST_AT_ONCE) as pool:
            return list(pool.map(lambda file: self._upload(*file), files))

    def _upload(self, path: str, content: bytes) -> FileUploadResponse:
        code, out = 1, "the path must be absolute"
        if PurePosixPath(path).is_absolute():
            code, out = self.said(self.on_it([
                "sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1"', "sh", path], given=True), given=content)
        return FileUploadResponse(path=path, error=out.strip()[-300:] if code else None)

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        done = []
        for path in paths:
            code, content = self.raw(self.on_it(["sh", "-c", 'head -c "$2" "$1" 2>/dev/null', "sh", path,
                                                 str(MAX_FILE + 1)]))
            wrong = "larger than may be taken out" if len(content) > MAX_FILE else "file_not_found" if code else None
            done.append(FileDownloadResponse(path=path, content=None if wrong else content, error=wrong))
        return done

    @classmethod
    def said(cls, command: list[str], *, given: bytes | None = None, timeout: float = 120) -> tuple[int, str]:
        """How a program on this machine ended, and all that it said."""
        code, out = cls.raw(command, given=given, timeout=timeout, most=MAX_OUTPUT, errors=True)
        return code, out.decode("utf-8", "replace")

    @staticmethod
    def raw(command: list[str], *, given: bytes | None = None, timeout: float = 120, most: int = MAX_FILE,
            errors: bool = False) -> tuple[int, bytes]:
        """Run the program and read at most `most` bytes of what it says: more would fill the server's memory."""
        try:
            process = subprocess.Popen(  # noqa: S603 - a fixed program, its arguments as a list
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if errors else subprocess.DEVNULL,
                stdin=subprocess.DEVNULL if given is None else subprocess.PIPE)
        except FileNotFoundError as exc:
            raise SandboxError(f"'{command[0]}' is not installed here", fix="install it, or name another program: for "
                               "Docker or Podman that is `docker.binary`") from exc
        late = threading.Timer(timeout, process.kill)
        late.start()
        try:
            with process:
                if given is not None and process.stdin is not None:
                    with suppress(BrokenPipeError):
                        process.stdin.write(given)
                        process.stdin.close()
                out = process.stdout.read(most + 1) if process.stdout is not None else b""
                if len(out) > most:
                    process.kill()
        finally:
            late.cancel()
        return process.returncode, out
