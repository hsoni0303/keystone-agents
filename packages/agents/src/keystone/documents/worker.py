"""Reads one file in a process of its own. A file comes from anyone, and the libraries that parse them are large: a
file made to hang one, eat memory or break it takes this process down, not the server. The process gets no
environment, so there is no secret in it to find.

`read_file` and `draw_pages` are the caller's side; `python -m keystone.documents.worker KIND PATH LIMITS` is the
other."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

from keystone.core.errors import KeystoneError
from keystone.documents.config import ReadLimits
from keystone.documents.model import Document, DocumentError

DRAW = "draw"


async def read_file(path: Path, kind: str, limits: ReadLimits | None = None) -> Document:
    """What the reader named `kind` finds in the file at `path`; `DocumentError` when it can't be read within
    `limits`."""
    return Document.model_validate(await _apart(limits or ReadLimits(), kind, path))


async def draw_pages(path: Path, pages: Sequence[int], dpi: int, limits: ReadLimits | None = None) -> dict[int, bytes]:
    """Pages of a PDF, or a picture file as its page 1, as JPEG."""
    answer = await _apart(limits or ReadLimits(), DRAW, path, json.dumps([list(pages), dpi]))
    return {int(page): base64.b64decode(image) for page, image in answer.items()}


async def _apart(limits: ReadLimits, what: str, path: Path, *more: str) -> dict[str, Any]:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-m", "keystone.documents.worker", what, str(path), limits.model_dump_json(), *more,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, stdin=asyncio.subprocess.DEVNULL,
        env={"LANG": "C.UTF-8", **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if "SYSTEMROOT" in os.environ else {})})
    try:
        async with asyncio.timeout(limits.seconds):
            out, _ = await process.communicate()
    except TimeoutError as exc:
        raise DocumentError(f"reading it took longer than {limits.seconds:g} seconds") from exc
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    try:
        answer: dict[str, Any] = json.loads(out)
    except ValueError as exc:
        raise DocumentError("it could not be read: it is damaged, or needs more memory than allowed") from exc
    if "error" in answer:
        raise DocumentError(answer["error"], fix=answer.get("fix"))
    return answer


def _limit(limits: ReadLimits) -> None:
    try:
        import resource
    except ImportError:  # Windows: only the time limit holds
        return
    size = limits.memory_mb * 1024 * 1024
    with suppress(ValueError, OSError):  # macOS doesn't limit it: there the time limit holds
        resource.setrlimit(resource.RLIMIT_AS, (size, size))
    seconds = int(limits.seconds) + 1
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def main(kind: str, path: str, given: str, draw: str = "") -> str:
    from keystone.documents import readers as _readers  # noqa: F401  (registers them)
    from keystone.documents.building import READERS, trimmed
    from keystone.documents.drawing import drawn

    limits = ReadLimits.model_validate_json(given)
    _limit(limits)
    try:
        if kind == DRAW:
            return json.dumps(drawn(Path(path), *json.loads(draw)))
        return trimmed(READERS.get(kind)(Path(path), limits), limits).model_dump_json()
    except KeystoneError as exc:
        return json.dumps({"error": exc.message, "fix": exc.fix})
    except MemoryError:
        return json.dumps({"error": "it needs more memory than allowed"})
    except Exception as exc:  # the parsers raise many unrelated types on damaged files
        return json.dumps({"error": f"it could not be read as {kind} ({type(exc).__name__}): it may be damaged, have a "
                                    "password, or not be a file of that kind"})


if __name__ == "__main__":
    sys.stdout.write(main(*sys.argv[1:5]))
