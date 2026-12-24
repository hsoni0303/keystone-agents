"""What code says to people in its own words: a heading, a button, a question. They are English, and a project says them
its own way under `display.words`, by the English text: `{"Next steps": "Nächste Schritte"}`.

Words for a model are none of these: they are instructions, and their wording was measured as it stands."""

from __future__ import annotations

import pkgutil
import string
from collections.abc import Mapping
from importlib import import_module

_KNOWN: set[str] = set()


def phrase(text: str) -> str:
    """Words for people, known by their English text, so that a project can say them otherwise (`Display.say`)."""
    _KNOWN.add(text)
    return text


def places(text: str) -> list[str]:
    """The names of what is filled into a text."""
    return sorted(name for _, name, _, _ in string.Formatter().parse(text) if name is not None)


def phrases() -> list[str]:
    """Every phrase of keystone, once all of its parts are loaded; a part whose extra isn't installed has none."""
    import keystone

    for module in pkgutil.walk_packages(keystone.__path__, "keystone.", onerror=lambda name: None):
        if ".image" in module.name or "migrations" in module.name or module.name.endswith("__main__"):
            continue
        try:
            import_module(module.name)
        except ImportError:
            continue
    return sorted(_KNOWN)


def filled(own: str, *known: str) -> str:
    """Words for a setting, where only `known` can be filled in; they may leave some out. A ValueError for any other:
    it would fail when they are said."""
    if strange := [name for name in places(own) if name not in known]:
        raise ValueError(f"nothing is filled in for {{{strange[0]}}}: there is {', '.join(f'{{{k}}}' for k in known)}")
    return own


def unfit(words: Mapping[str, str]) -> list[str]:
    """The phrases whose own words leave out, or add, something that is filled in."""
    return [text for text, own in words.items() if places(text) != places(own)]
