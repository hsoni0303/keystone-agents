"""Artifacts kept for the person: a folder for each, with its files, what was measured of it, and the spec it was made
from (a new version starts there)."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from keystone.artifacts.config import ArtifactsConfig
from keystone.artifacts.kinds import Made
from keystone.core.errors import NotFoundError
from keystone.core.folders import ChatFolders
from keystone.core.results import utcnow


class FileInfo(BaseModel):
    name: str
    media_type: str
    size: int


class Artifact(BaseModel):
    """One artifact, as listed to the person."""

    id: str
    kind: str
    title: str
    files: list[FileInfo]
    record: dict[str, Any] = Field(default_factory=dict)
    data: dict[str, Any] | None = None
    notes: list[str] = Field(default_factory=list)
    revises: str | None = None
    in_chat: bool = False
    """It belongs among the words of the answer; the rest opens beside the chat."""
    made_at: datetime = Field(default_factory=utcnow)


class ArtifactStore:
    def __init__(self, config: ArtifactsConfig, root: Path | None = None) -> None:
        self.config = config
        self.folders = ChatFolders((root or Path.cwd()) / config.dir, "artifact")

    def list(self, thread: str) -> list[Artifact]:
        return self.folders.described(thread, Artifact)

    def _folder(self, thread: str, artifact: str) -> Path:
        return self.folders.chat(thread) / self.find(thread, artifact).id

    def find(self, thread: str, artifact: str) -> Artifact:
        for made in self.list(thread):
            if made.id == artifact:
                return made
        raise NotFoundError(f"no artifact '{artifact}' in this chat")

    def file(self, thread: str, artifact: str, name: str) -> Path:
        """Where one of an artifact's files is. Only names it was made with are known: never a path."""
        if name not in {f.name for f in self.find(thread, artifact).files}:
            raise NotFoundError(f"{artifact} has no file '{name}'")
        return self._folder(thread, artifact) / "files" / name

    def spec(self, thread: str, artifact: str) -> str:
        return (self._folder(thread, artifact) / "spec.json").read_text("utf-8")

    def add(self, thread: str, kind: str, made: Made, spec: str = "null", revises: str | None = None,
            in_chat: bool = False) -> Artifact:
        if self.config.keep_days is not None:
            self.folders.sweep(self.config.keep_days)
        with self.folders.filling(thread) as folder:
            (folder / "files").mkdir()
            for file in made.files:
                (folder / "files" / file.name).write_bytes(file.data)
            (folder / "spec.json").write_text(spec, "utf-8")
            about = Artifact(id=folder.name, kind=kind, title=made.title, record=made.record, data=made.data,
                             notes=made.notes, revises=revises, in_chat=in_chat,
                             files=[FileInfo(name=f.name, media_type=f.media_type, size=len(f.data))
                                    for f in made.files])
            self.folders.describe(folder, about)
        return about

    def remove(self, thread: str, artifact: str) -> Artifact:
        found = self.find(thread, artifact)
        shutil.rmtree(self._folder(thread, artifact))
        return found
