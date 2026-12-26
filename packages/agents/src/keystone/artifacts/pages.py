"""A small web app as one page (.html) that is walled in, wherever it is opened. Its code was written by a model that
may have read hostile text, so nothing here trusts it.

The outer page is ours. It shows the app in a frame of its own (`sandbox`, so with an origin that is nobody's) that has
no way out: no request, no form, no window, no other address, and only the scripts that were in it when it was made, by
their hashes. What the outer page itself forbids holds in the frame too, and keeps the frame from going elsewhere. The
figures stand beside the code as data; `inside.js` hands them to it."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from html import escape
from importlib import resources
from typing import Any

from keystone.artifacts.config import Theme

NOTHING_OUT = {
    "default-src": "'none'", "style-src": "'unsafe-inline'", "img-src": "data:", "font-src": "data:",
    "form-action": "'none'", "base-uri": "'none'"}
"""What a page may load: what is in it. The rest falls under `default-src`: requests, frames, workers, media."""
_BEFORE_SCRIPT = 'page(function (data, show, sum, label, bars) {\n"use strict";\n'


@dataclass(frozen=True)
class App:
    """The parts of a page: those a model wrote, and those code put in."""

    title: str
    body: str
    script: str
    styles: str
    data: dict[str, Any]
    sources: list[str]
    """Where the data comes from and when it was read, and what is to be known about it."""
    theme: Theme = field(default_factory=Theme)
    lang: str = "en"


@cache
def _part(name: str) -> str:
    return (resources.files("keystone.artifacts") / "page" / name).read_text("utf-8")


def policy(directives: Mapping[str, str]) -> str:
    return "; ".join(f"{name} {value}".strip() for name, value in directives.items())


def _hash(script: str) -> str:
    return f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'"


def _in_script(value: Any) -> str:
    """Data as JSON that can't end the element it stands in."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def _head(csp: str, styles: str, title: str, lang: str) -> str:
    return (f'<!doctype html><html lang="{escape(lang)}"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
            '<meta http-equiv="x-dns-prefetch-control" content="off"><meta name="referrer" content="no-referrer">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{escape(title)}</title><style>{styles}</style>")


def _day_and_night(color: str) -> str:
    """A colour of the theme, lighter where the page is dark."""
    return f"light-dark({color},color-mix(in oklab,{color},white 35%))"


def _script(app: App) -> str:
    return _BEFORE_SCRIPT + app.script.replace("\r", "") + "\n});"


def _around_data(app: App, csp: str) -> tuple[str, str]:
    """What stands in the frame before the data, and after it."""
    colors = "".join(f"--c{n}:{_day_and_night(color)};" for n, color in enumerate(app.theme.palette, 1))
    styles = f":root{{--accent:{_day_and_night(app.theme.accent)};{colors}}}\n{_part('inside.css')}\n{app.styles}"
    return (_head(csp, styles, app.title, app.lang) + '<script type="application/json" id="data">',
            f"</script><script>{_part('inside.js')}</script><script>{_script(app)}</script></head>"
            f"<body>{app.body}</body></html>")


def build(app: App) -> str:
    """The page as one file."""
    shell = _part("shell.js")
    csp = policy(NOTHING_OUT | {"script-src": " ".join(map(_hash, (shell, _part("inside.js"), _script(app))))})
    before, after = _around_data(app, csp)
    held = {"before": before, "after": after, "data": app.data, "sources": app.sources}
    return (f"{_head(csp, _part('shell.css'), app.title, app.lang)}</head><body><h1>{escape(app.title)}</h1>"
            f'<iframe sandbox="allow-scripts"></iframe><footer><ul id="sources"></ul></footer>'
            f'<script type="application/json" id="held">{_in_script(held)}</script><script>{shell}</script>'
            "</body></html>")


def lines_before_script(app: App) -> int:
    """How many lines of what stands in the frame come before the first of the app's own script."""
    before, after = _around_data(app, "")
    return (before + after[:after.index(_BEFORE_SCRIPT)] + _BEFORE_SCRIPT).count("\n")
