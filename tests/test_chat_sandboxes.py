"""The sandboxes chats keep: one at work is left alone, and one unreadable file doesn't cost the others."""

import os
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from keystone.core.run import RunContext
from keystone.core.shell import SandboxError
from keystone.sandbox import boxes
from keystone.sandbox.boxes import ChatSandbox


def test_a_new_chat_ends_no_sandbox_at_work(monkeypatch: pytest.MonkeyPatch) -> None:
    here = threading.local()
    monkeypatch.setattr(boxes, "get_runtime", lambda: None)
    monkeypatch.setattr(boxes, "current", lambda _: here.ctx)
    working, go_on, ended = threading.Event(), threading.Event(), []

    def execute(command: str, timeout: int | None = None) -> Any:
        if command == "long":
            working.set()
            go_on.wait(5)
        return boxes.ExecuteResponse(output=command, exit_code=0)

    chats = ChatSandbox(lambda: SimpleNamespace(execute=execute), seconds=600, most=1, end=ended.append)

    def run(chat: str, command: str) -> Any:
        here.ctx = RunContext(thread_id=chat)
        return chats.execute(command)

    first = threading.Thread(target=run, args=("one", "long"))
    first.start()
    working.wait(5)
    with pytest.raises(SandboxError):
        run("two", "short")
    assert ended == []
    go_on.set()
    first.join()
    assert run("two", "short").output == "short"
    assert len(ended) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_an_unreadable_file_leaves_the_others_kept(tmp_path: Path) -> None:
    program = tmp_path / "keep.py"
    program.write_text((Path(boxes.__file__).parent / "image" / "keep.py").read_text())
    work = tmp_path / "work"
    (work / "closed").mkdir(parents=True)
    (work / "a.txt").write_text("a")
    (work / "b.txt").write_text("b")
    (work / "b.txt").chmod(0)
    (work / "closed").chmod(0)
    try:
        said = subprocess.run([sys.executable, program, "save", "1000000", "-"], cwd=work, capture_output=True,
                              text=True, check=True).stdout
    finally:
        (work / "closed").chmod(0o700)
    assert said.startswith("saved")
    listed = subprocess.run(["tar", "tzf", tmp_path / "kept.tgz"], capture_output=True, text=True, check=True).stdout
    assert listed.split() == ["a.txt"]
