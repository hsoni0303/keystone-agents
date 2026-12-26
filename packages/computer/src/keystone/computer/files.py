"""The person's computer as the place where Deep Agents' file tools work (`filesystem: computer`)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from deepagents.backends.protocol import ExecuteResponse, FileDownloadResponse, FileUploadResponse
from deepagents.backends.sandbox import BaseSandbox
from langgraph.runtime import get_runtime

from keystone.computer.computers import Computers
from keystone.computer.machine import ComputerRefusedError
from keystone.core.run import current


def _there(name: str) -> Any:
    async def call(self: ComputerFiles, *arguments: Any, **named: Any) -> Any:
        method: Callable[..., Awaitable[Any]] = getattr(await self.machine(), name)
        return await method(*arguments, **named)

    return call


class ComputerFiles(BaseSandbox):
    """Each call goes to the computer of the person who asks, started when it is first needed."""

    def __init__(self, computers: Computers) -> None:
        self.computers = computers

    @property
    def id(self) -> str:
        return "computer"

    async def machine(self) -> BaseSandbox:
        ctx = current(get_runtime())
        found = await self.computers.ready(ctx.principal, ctx.thread_id)
        if found.hand == "person":
            raise ComputerRefusedError("the person has the computer in hand now")
        return found.machine

    als: Any = _there("als")
    aread: Any = _there("aread")
    awrite: Any = _there("awrite")
    aedit: Any = _there("aedit")
    adelete: Any = _there("adelete")
    aglob: Any = _there("aglob")
    agrep: Any = _there("agrep")
    aexecute: Any = _there("aexecute")
    aexecute_with_offload: Any = _there("aexecute_with_offload")
    aupload_files: Any = _there("aupload_files")
    adownload_files: Any = _there("adownload_files")

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        raise self._waits()

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        raise self._waits()

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        raise self._waits()

    @staticmethod
    def _waits() -> ComputerRefusedError:
        return ComputerRefusedError("a computer is used with `await`: ask the agent with `ks.ask` or `ks.stream`")
