"""Plug-in machinery shared by every area: named registries, `module:attr` imports, `impl:` blocks and the
`keystone.plugins` entry-point group.

Every replaceable part of keystone is looked up through a `Registry`. A user's own implementation is registered
the same way as keystone's built-ins, so nothing distinguishes them at run time.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
from collections.abc import Callable, Iterator, Mapping
from importlib.metadata import entry_points
from typing import Any, Generic, TypeVar, overload

from pydantic import Field

from keystone.core.errors import NotFoundError, PluginError
from keystone.core.strict import Strict

T = TypeVar("T")

ENTRY_POINT_GROUP = "keystone.plugins"


def import_object(path: str) -> Any:
    """Import `package.module:attr` (or `package.module.attr`)."""
    module_name, sep, attr = path.partition(":")
    if not sep:
        module_name, _, attr = path.rpartition(".")
    if not module_name or not attr:
        raise PluginError(f"'{path}' is not an import path", fix="write it as 'package.module:attribute'")
    try:
        obj: Any = importlib.import_module(module_name)
    except ImportError as exc:
        raise PluginError(f"cannot import '{module_name}': {exc}", fix="check the module is installed") from exc
    for part in attr.split("."):
        try:
            obj = getattr(obj, part)
        except AttributeError as exc:
            raise PluginError(f"'{module_name}' has no attribute '{attr}'") from exc
    return obj


class ImplSpec(Strict):
    """A user's own implementation named in config: `{impl: pkg.mod:factory, config: {...}}`."""

    impl: str
    config: dict[str, Any] = Field(default_factory=dict)


def build_impl(spec: ImplSpec | Mapping[str, Any], **extra: Any) -> Any:
    """Build the object an `impl:` block names: call the factory with its config, or return a non-callable as is."""
    impl = spec if isinstance(spec, ImplSpec) else ImplSpec.model_validate(spec)
    target = import_object(impl.impl)
    if inspect.isclass(target) or callable(target):
        return target(**{**extra, **impl.config})
    if impl.config:
        raise PluginError(f"'{impl.impl}' is not callable, so it takes no config")
    return target


async def called(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """What a function of somebody's own returns, async or not. One that is not has a thread, so that nothing else
    waits for it."""
    if inspect.iscoroutinefunction(function):
        return await function(*args, **kwargs)
    said = await asyncio.to_thread(function, *args, **kwargs)
    return await said if inspect.isawaitable(said) else said


class Registry(Generic[T]):
    """Named implementations of one kind of part (tools, checks, artifact kinds, providers, …)."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._items: dict[str, T] = {}

    @overload
    def register(self, name: str, item: T, *, replace: bool = False) -> T: ...
    @overload
    def register(self, name: str, item: None = None, *, replace: bool = False) -> Callable[[T], T]: ...

    def register(self, name: str, item: T | None = None, *, replace: bool = False) -> T | Callable[[T], T]:
        """Register `item` under `name`; used bare or as a decorator."""

        def add(obj: T) -> T:
            if name in self._items and not replace and self._items[name] is not obj:
                raise PluginError(
                    f"a {self.kind} named '{name}' is already registered",
                    fix="pick another name, or pass replace=True to override it on purpose",
                )
            self._items[name] = obj
            return obj

        return add(item) if item is not None else add

    def get(self, name: str) -> T:
        try:
            return self._items[name]
        except KeyError:
            known = ", ".join(sorted(self._items)) or "none"
            raise NotFoundError(f"no {self.kind} named '{name}' (known: {known})") from None

    def resolve(self, ref: str | T) -> T:
        """A registered name, an import path, or the object itself."""
        if not isinstance(ref, str):
            return ref
        if ref in self._items:
            return self._items[ref]
        if ":" in ref:
            return import_object(ref)  # type: ignore[no-any-return]
        return self.get(ref)

    def names(self) -> list[str]:
        return sorted(self._items)

    def items(self) -> Iterator[tuple[str, T]]:
        return iter(sorted(self._items.items()))

    def __contains__(self, name: object) -> bool:
        return name in self._items

    def __len__(self) -> int:
        return len(self._items)


_REGISTRIES: dict[str, Registry[Any]] = {}


def registry(kind: str) -> Registry[Any]:
    """The process-wide registry for a kind of part, created on first use."""
    if kind not in _REGISTRIES:
        _REGISTRIES[kind] = Registry(kind)
    return _REGISTRIES[kind]


_ENTRY_POINTS_STATE = {"loaded": False}


def load_entry_points(*, force: bool = False) -> list[str]:
    """Run every `keystone.plugins` entry point once. Each names a callable taking no arguments that registers its
    parts (or a module whose import registers them). Returns the names loaded."""
    if _ENTRY_POINTS_STATE["loaded"] and not force:
        return []
    loaded = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            target = ep.load()
        except Exception as exc:
            raise PluginError(f"plug-in '{ep.name}' ({ep.value}) failed to load: {exc}") from exc
        if callable(target):
            target()
        loaded.append(ep.name)
    _ENTRY_POINTS_STATE["loaded"] = True
    return loaded


def import_modules(modules: list[str]) -> None:
    """Import the plug-in modules a project names under `plugins:`; importing them registers their parts."""
    for name in modules:
        try:
            importlib.import_module(name)
        except ImportError as exc:
            raise PluginError(f"plug-in module '{name}' cannot be imported: {exc}") from exc
