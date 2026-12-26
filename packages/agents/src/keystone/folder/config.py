"""The `folder:` section of keystone.yaml."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict
from keystone.documents.config import ReadLimits


class FolderConfig(Strict):
    dir: str = Field(default="var/folders", description="where the folders are kept, relative to the project")
    max_bytes: int = Field(default=25_000_000, gt=0, description="size of one file")
    max_files: int = Field(default=500, ge=1, description="files one person may have")
    max_total_bytes: int = Field(default=500_000_000, gt=0, description="size of all files of one person")
    show_chars: int = Field(default=12_000, gt=0, description="text of a file an agent sees at once; the rest is held")
    read: ReadLimits = Field(default_factory=ReadLimits, description="what reading one file may cost")
