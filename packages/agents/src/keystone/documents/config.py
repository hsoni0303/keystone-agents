"""`files:` in keystone.yaml: where files people attach are kept, and how much of one is read."""

from __future__ import annotations

from pydantic import Field

from keystone.core.strict import Strict


class ReadLimits(Strict):
    """What reading one file may cost. A file comes from anyone, so it is read in a process of its own, which is
    stopped at these limits."""

    max_pages: int = Field(default=300, ge=1, description="pages or slides read; the rest is named as left out")
    max_rows: int = Field(default=50_000, ge=1, description="rows kept of each table; a cut table says so")
    max_cells: int = Field(default=1_000_000, ge=1, description="cells kept of all tables of one file together")
    max_tables: int = Field(default=50, ge=1, description="tables read of one file")
    max_unpacked_bytes: int = Field(default=300_000_000, gt=0, description="size of an Office file once unpacked")
    seconds: float = Field(default=60.0, gt=0, description="time for one file")
    memory_mb: int = Field(default=2_048, ge=256, description="memory for one file")


class PictureConfig(Strict):
    """Reading pages that are a picture (a scan, a photo) and tables drawn without rules, with a model that sees."""

    model: str | None = Field(default=None, description="the named model that looks at them; none: the default one")
    max_pages: int = Field(default=40, ge=0, description="pages of one file looked at; 0: none")
    seconds: float = Field(default=240.0, gt=0, description="no page is started after this")
    parallel: int = Field(default=4, ge=1, description="pages looked at at once")
    dpi: int = Field(default=150, ge=72, le=300, description="how finely a page is drawn")


class FilesConfig(Strict):
    dir: str = Field(default="var/files", description="folder for attached files, relative to the project")
    max_bytes: int = Field(default=25_000_000, gt=0, description="size of one file")
    max_files: int = Field(default=20, ge=1, description="files in one chat")
    max_total_bytes: int = Field(default=1_000_000_000, gt=0, description="size of all files one person keeps")
    keep_days: float | None = Field(default=None, gt=0, description="then they are removed; null: kept")
    show_chars: int = Field(default=12_000, gt=0, description="text shown at once; the rest stays held")
    read: ReadLimits = Field(default_factory=ReadLimits, description="what reading one file may cost")
    pictures: PictureConfig = Field(default_factory=PictureConfig, description="pages that are pictures")
