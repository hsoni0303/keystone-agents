"""Pages as pictures, for a model that sees. Runs in the reading process (`worker`): the file is somebody else's."""

from __future__ import annotations

import base64
import io
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from keystone.core.errors import require_extra
from keystone.documents.building import READERS
from keystone.documents.config import ReadLimits
from keystone.documents.model import Document, DocumentError

LONGEST_SIDE, MOST_PIXELS = 2200, 60_000_000


@READERS.register("picture")
def read_picture(path: Path, limits: ReadLimits) -> Document:
    """A photo or a screenshot: one page that is a picture."""
    _open(path).verify()
    return Document(kind="picture", pages=1, scans=[1])


def _open(path: Path) -> Any:
    require_extra("PIL", "files")
    from PIL import Image, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MOST_PIXELS
    try:
        return Image.open(path)
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise DocumentError("it is not a picture of that kind, or is far too large") from exc


def drawn(path: Path, pages: Sequence[int], dpi: int) -> dict[int, str]:
    """Each page as a JPEG, in base64."""
    if path.suffix.lower() != ".pdf":
        from PIL import ImageOps

        return {1: _jpeg(ImageOps.exif_transpose(_open(path)))}
    pdfium = require_extra("pypdfium2", "files")
    with pdfium.PdfDocument(str(path)) as pdf:
        return {n: _jpeg(pdf[n - 1].render(scale=dpi / 72).to_pil()) for n in pages}


def _jpeg(image: Any) -> str:
    image = image.convert("RGB")
    image.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return base64.b64encode(out.getvalue()).decode()
