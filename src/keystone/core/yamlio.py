"""YAML read with the line of every key kept, so config errors can name the file and line."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from keystone.core.errors import ConfigError, Location

PathKey = tuple[str | int, ...]


class LineMap:
    """The line (1-based) of each key path in one YAML file."""

    def __init__(self, file: str | None = None) -> None:
        self.file = file
        self._lines: dict[PathKey, int] = {}

    def set(self, path: PathKey, line: int) -> None:
        self._lines[path] = line

    def line(self, path: PathKey) -> int | None:
        """The line of `path`, or of its nearest parent that has one."""
        for end in range(len(path), -1, -1):
            if (found := self._lines.get(tuple(path[:end]))) is not None:
                return found
        return None

    def locate(self, path: PathKey) -> Location:
        dotted = ".".join(str(p) for p in path) or None
        return Location(file=self.file, line=self.line(path), path=dotted)

    def merged(self, other: LineMap, prefix: PathKey = ()) -> None:
        for path, line in other._lines.items():
            self._lines.setdefault(prefix + path, line)


def _construct(node: yaml.Node, path: PathKey, lines: LineMap, scalars: yaml.SafeLoader) -> Any:
    lines.set(path, node.start_mark.line + 1)
    if isinstance(node, yaml.MappingNode):
        out: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = scalars.construct_object(key_node)
            out[key] = _construct(value_node, (*path, key), lines, scalars)
            lines.set((*path, key), key_node.start_mark.line + 1)
        return out
    if isinstance(node, yaml.SequenceNode):
        return [_construct(item, (*path, i), lines, scalars) for i, item in enumerate(node.value)]
    return scalars.construct_object(node)


def loads(text: str, file: str | None = None) -> tuple[Any, LineMap]:
    """Parse YAML text; returns the data and its line map."""
    lines = LineMap(file)
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        raise ConfigError(
            f"YAML syntax error: {getattr(exc, 'problem', exc)}",
            location=Location(file=file, line=mark.line + 1 if mark else None),
            fix="fix the indentation or quoting at that line",
        ) from exc
    if node is None:
        return None, lines
    return _construct(node, (), lines, yaml.SafeLoader("")), lines


def load(path: str | Path) -> tuple[Any, LineMap]:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}", location=Location(file=str(path))) from exc
    return loads(text, str(path))


def read(path: str | Path) -> Any:
    """The data of a YAML file, without line numbers."""
    return load(path)[0]
