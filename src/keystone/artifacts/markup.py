"""What can be said of a page's code by reading it: what it may not hold, names nobody declared, and the words a
reader sees. It helps the writer to a page that works. It is no wall: `keystone.artifacts.pages` is that, whatever
the code holds."""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping
from html.parser import HTMLParser

VOID = frozenset({"area", "br", "col", "hr", "img", "input", "source", "track", "wbr"})
CLOSED_BY_OTHERS = frozenset({"p", "li", "dt", "dd", "tr", "td", "th", "thead", "tbody", "tfoot", "option", "optgroup",
                              "colgroup", "caption"})
NOT_HERE = {
    "script": "code goes into `script`", "style": "styles go into `styles`",
    **dict.fromkeys(("html", "head", "body", "title"), "`body` is only what stands inside the page's body"),
    **dict.fromkeys(("iframe", "frame", "object", "embed", "link", "meta", "base", "portal"),
                    "a page has nothing but its own code and data"),
    "form": "nothing can be sent from a page: use the fields without a form around them"}
SHOWN = frozenset({"alt", "title", "placeholder", "aria-label", "label"})
LEADS_AWAY = frozenset({"src", "href", "xlink:href", "srcset", "poster", "action", "formaction", "ping", "data",
                        "background"})
UNAVAILABLE = re.compile(
    r"(?<![\w.$])(?:fetch|importScripts|alert|confirm|prompt)\s*\(|\b(?:XMLHttpRequest|WebSocket|EventSource|Worker|"
    r"RTCPeerConnection|sendBeacon|localStorage|sessionStorage|indexedDB)\b|\bdocument\.cookie\b|\bwindow\.open\b|"
    r"\beval\s*\(|\bnew Function\b|(?<![\w.$])import\s*\(")
_DATA_NAME = re.compile(r"(?<![\w.$])data(?:(?:\.|\?\.)([A-Za-z_$][\w$]*)|\[\s*[\"'`]([^\"'`]+)[\"'`]\s*\])")
_DATA_AGAIN = re.compile(r"\b(?:const|let|var)\s+data\b|(?<![\w.$])data\s*=>|\(\s*(?:[\w$]+\s*,\s*)*data\s*"
                         r"(?:,\s*[\w$]+\s*)*\)\s*(?:=>|\{)")
_PATH = re.compile(r"""["'`]([a-z][A-Za-z_]*)\.([^"'`\n]+)["'`]""")
_TEXT = re.compile(r"""(?P<call>\(\s*)?(?P<quote>["'`])(?P<text>(?:(?!(?P=quote)).)*)(?P=quote)""")
_URL = re.compile(r"""url\(\s*["']?(?!data:|#)""", re.IGNORECASE)


class Body(HTMLParser):
    """The body of a page, read: what is wrong with it, and every text a reader sees."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.wrong: list[str] = []
        self.texts: list[str] = []
        self.empty: dict[str, set[str]] = {}
        """The places with an `id` that hold nothing yet, each with what code could find it by."""
        self._open: list[str] = []
        self._just: tuple[str, set[str]] | None = None
        self.feed(html)
        self.close()
        self.wrong += [f"<{tag}> is never closed" for tag in self._open if tag not in CLOSED_BY_OTHERS]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in NOT_HERE:
            self.wrong.append(f"<{tag}> can't be used: {NOT_HERE[tag]}")
        for name, value in attrs:
            if name.startswith("on"):
                self.wrong.append(f"{name}=\"…\" on <{tag}> does not run here: use addEventListener in `script`")
            elif name in LEADS_AWAY and not (value or "#").strip().startswith(("#", "data:")):
                self.wrong.append(f"{name}=\"{(value or '')[:60]}\" on <{tag}> leads out of the page: nothing out "
                                  "there can be loaded or opened")
            elif value and (name in SHOWN or (name == "value" and tag == "input"
                                              and dict(attrs).get("type") in ("button", "submit", "reset"))):
                self.texts.append(value)
        named = dict(attrs)
        self._just = (one, {tag, *(named.get("class") or "").split()}) if (one := named.get("id")) else None
        if tag not in VOID:
            self._open.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self._open.pop()

    def handle_endtag(self, tag: str) -> None:
        if self._just is not None and self._open[-1:] == [tag]:
            self.empty[self._just[0]] = self._just[1]
        self._just = None
        if tag not in self._open:
            if tag not in VOID and tag not in CLOSED_BY_OTHERS:
                self.wrong.append(f"</{tag}> closes nothing")
            return
        while (last := self._open.pop()) != tag:
            if last not in CLOSED_BY_OTHERS:
                self.wrong.append(f"<{last}> is not closed before </{tag}>")

    def handle_data(self, data: str) -> None:
        if data.strip():
            self._just = None
            self.texts.append(" ".join(data.split()))


def never_filled(empty: Mapping[str, Collection[str]], script: str, styles: str) -> Iterator[str]:
    """The empty places of a page that no code looks up and no style draws: what was to stand there is missing for its
    reader. A variable of the same name is no sign of either: the figure may be worked out and never put in."""
    texts = [(m.group("call"), m.group("text")) for m in _TEXT.finditer(script)]
    sought = {word for call, text in texts if call for word in re.findall(r"[\w-]+", text)}
    for one, others in empty.items():
        by_id = re.compile(rf"#{re.escape(one)}(?![\w-])")
        looked_up = any(by_id.search(text) or (text and (one.startswith(text) or one.endswith(text)))
                        for _, text in texts)
        used = re.search(rf"(?<![\w.$]){re.escape(one)}\.(?:textContent|inner|append|prepend|replace|insert)", script)
        if not (looked_up or used or sought & {*others} or by_id.search(styles)):
            yield (f'the place with id="{one}" is empty, and `script` never puts anything there: fill it, or leave '
                   'it out')


def in_styles(styles: str) -> Iterator[str]:
    if "</" in styles or "<!--" in styles:
        yield "`styles` holds a tag: it is CSS only"
    if "@import" in styles.lower() or _URL.search(styles):
        yield "styles can load nothing: leave out @import and url(…), or give a small picture as url(data:…)"


def in_script(script: str, figures: Collection[str], lists: Mapping[str, Collection[str]]) -> Iterator[str]:
    """What is wrong with the code. `lists`: the columns of each."""
    if re.search(r"</script|<!--", script, re.IGNORECASE):
        yield "`script` holds a tag that would end it: write it in two parts, '<' + '/script'"
    if found := sorted({m.group(0).rstrip("( ") for m in UNAVAILABLE.finditer(script)}):
        yield f"{', '.join(found)}: not available in a page, which has only `data` and what is on it"
    if _DATA_AGAIN.search(script):
        yield "`data` is what the page was given: call nothing else so"
        return
    there = [*figures, *lists]
    named = {m.group(1) or m.group(2) for m in _DATA_NAME.finditer(script)}
    if missing := sorted(named - {*there}):
        yield f"data.{', data.'.join(missing)}: not declared in `data`, where there is {', '.join(there) or 'nothing'}"
    for name, column in dict.fromkeys(_PATH.findall(script)):
        if name in lists and column not in lists[name]:
            yield f'"{name}.{column}": {name} has no such column; it has {", ".join(lists[name])}'
