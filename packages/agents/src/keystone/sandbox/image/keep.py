"""Packs the files of the folder it is started in, and unpacks them in another sandbox. It runs in the sandbox.

    keep.py save <bytes> <seen>   pack them unless they are as they were `seen`: `same`, `saved <seen>`, or
                                  `large <seen>` when they would be more than `bytes`, which leaves no pack
    keep.py load                  unpack: `loaded`"""

import hashlib
import os
import sys
import tarfile
from pathlib import Path

PACKED = Path(__file__).resolve().parent / "kept.tgz"


def seen(root):
    """What tells whether any file was made, changed or removed since."""
    found = hashlib.blake2b(digest_size=16)
    for folder, folders, names in os.walk(root):
        folders.sort()
        for name in sorted([*names, *folders]):
            path = os.path.join(folder, name)
            at = os.lstat(path)
            found.update(f"{path}\0{at.st_mode}\0{at.st_size}\0{at.st_mtime_ns}\0{at.st_ino}\n".encode())
    return found.hexdigest()


class Room:
    """Where the pack is written, until it is more than may be kept."""

    def __init__(self, most):
        self.file, self.left = PACKED.open("wb"), most

    def write(self, data):
        self.left -= len(data)
        if self.left < 0:
            raise OverflowError
        return self.file.write(data)


def kept(one):
    """Whether something goes into the pack: no device, and nothing that may not be read."""
    readable = one.issym() or os.access(one.name, os.R_OK | (os.X_OK if one.isdir() else 0))
    return one if readable and not one.isdev() else None


def save(most, before):
    now = seen(".")
    if now == before:
        return "same"
    room = Room(most)
    try:
        with tarfile.open(fileobj=room, mode="w|gz", compresslevel=1) as pack:
            for name in sorted(os.listdir(".")):
                pack.add(name, filter=kept)
    except (OverflowError, OSError):
        PACKED.unlink()
        return f"large {now}"
    finally:
        room.file.close()
    return f"saved {now}"


def load():
    with tarfile.open(PACKED) as pack:
        pack.extractall(".", filter="fully_trusted")  # noqa: S202 - its own files, in the sandbox
    PACKED.unlink()
    return "loaded"


print(save(int(sys.argv[2]), sys.argv[3]) if sys.argv[1] == "save" else load())
