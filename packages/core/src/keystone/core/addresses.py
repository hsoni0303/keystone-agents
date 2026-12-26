"""Web addresses in a run. An address a model wrote itself can carry held data to whoever runs the site: when the run
opens it, when a client loads it as an image, or when the person clicks it. So `fetch_page` opens only addresses the
run was given, and text shown to the person loses every other one (G13)."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from typing import Any, get_args

import httpx

from keystone.core.errors import KeystoneError
from keystone.core.references import bare, resolve, strings
from keystone.core.results import Results
from keystone.core.run import RunContext
from keystone.core.specparts import FileTool
from keystone.core.state import PAGES_READ, SHUT_SITES, person_words
from keystone.core.words import phrase

REMOVED = phrase("[address removed]")
OWN_WORK = frozenset({"terminal", *get_args(FileTool)})
"""Tools that bring back what the agent may have put together itself: the output of its commands, its own files."""
BROWSER = frozenset({"browser_open", "browser_look", "browser_act"})
"""Tools that show a page as it stands open: its address is where the browser is, whoever typed it."""

_DESTINATION = r"[ \t]*\n?[ \t]*(?P<to><[^>\n]*>|[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)"
_DEFINITION = re.compile(rf"^(?P<lead>[ \t>*+-]*)\[(?P<name>[^\]\n]+)\]:{_DESTINATION}[^\n]*$", re.MULTILINE)
_INLINE = re.compile(rf"\[(?P<label>[^\[\]]*)\]\({_DESTINATION}[^)]*\)")
_OUTER = re.compile(rf"\[(?P<label>(?:[^\[\]]|\[[^\[\]]*\])*)\]\({_DESTINATION}[^)]*\)")
_IMAGE = re.compile(r"!(?=\[)")
_TAG = re.compile(r"</?[a-z][a-z0-9-]*(?:\s[^<>]*|/)?>", re.IGNORECASE)
_LOADS = re.compile(r"\b(?:src\w*|href|data|poster|action|formaction|background|style|on\w+)\s*=|^</?\s*(?:script|"
                    r"style|iframe|object|embed|link|meta|base|form|svg|math)\b", re.IGNORECASE)
_BARE = re.compile(r"(?:\b(?:https?|ftp|wss?|file)\s?:[/\\]{1,}|\b(?:javascript|data|vbscript):(?=\S)|\bwww\.)"
                   r"[^\s<>\"'`|]+", re.IGNORECASE)
_PAGE = re.compile(r"#page=\d+$")
"""The page of a PDF, which code adds to an address that was given."""
_AFTER = ".,;:!?*_~'\""
_UNDER_A_COUNTRY = frozenset({"co", "com", "org", "net", "gov", "ac", "edu"})
"""As in `example.co.uk`."""


def host_of(url: str) -> str:
    """The address's host as it goes over the wire: lower case, with letters outside ASCII in their `xn--` form, so a
    look-alike of a listed name is never taken for it. Empty when there is none."""
    try:
        return httpx.URL(url).raw_host.decode("ascii").rstrip(".").lower()
    except (httpx.InvalidURL, UnicodeError, ValueError):
        return ""


def addresses_in(text: str) -> list[str]:
    """The addresses a text names with their scheme, or with `www.`."""
    return list(dict.fromkeys(found.group().rstrip(_AFTER + ")]}") for found in _BARE.finditer(text)))


def on_site(url: str, sites: Iterable[str]) -> bool:
    """Whether `url` is on one of `sites`, or a subdomain of one."""
    host = host_of(url)
    names = [host_of(f"https://{site}") for site in sites]
    return bool(host) and any(name and (host == name or host.endswith("." + name)) for name in names)


def front_page(url: str) -> str:
    """The front page of the site of an address: `https://www.example.com`. Empty where the name could itself carry
    something: a subdomain, whose owner sees each name asked for, a port, a number."""
    host = host_of(url)
    names = host.removeprefix("www.").split(".")
    country = len(names) == 3 and len(names[2]) == 2 and names[1] in _UNDER_A_COUNTRY
    return f"https://{host}" if (len(names) == 2 or country) and names[-1].isalpha() and all(names) else ""


class GivenAddresses:
    """The addresses a run was given: by the person, by a held result, by the pack's own texts, or on a site the
    project trusts (`web.fetch.sites`)."""

    def __init__(self, ctx: RunContext, messages: Iterable[Any] = (), sites: Iterable[str] | None = None) -> None:
        self.ctx = ctx
        self.sites = list(ctx.service("trusted_sites") or [] if sites is None else sites)
        self.said = person_words(ctx, messages)
        if (pack := ctx.pack) is not None:
            self.said += [*pack.prompts.values(), *pack.definitions.values()]
        self._held: list[tuple[list[str], list[str]]] | None = None
        self._opened: set[str | None] = set()

    def held(self) -> list[tuple[list[str], list[str]]]:
        """Every held result's text, beside the text of its own arguments. What an agent wrote and read back is none:
        it could carry anything out in an address put together from pieces."""
        if self._held is None:
            found = [r for r in Results(self.ctx.store).all() if r.is_source and r.source not in OWN_WORK]
            self._opened = {r.value.get("url") for r in found if r.source in BROWSER and isinstance(r.value, dict)}
            self._held = [(list(strings(r.value)), list(strings(r.args))) for r in found]
        return self._held

    def __contains__(self, url: object) -> bool:
        """A result whose own arguments contain the address only repeats what the model typed, so it doesn't count.
        The address of a page that stands open in the browser does: the source of what was read there."""
        if not isinstance(url, str) or not url:
            return False
        bare = url.split("://", 1)[-1].rstrip("/")
        if on_site(url if "://" in url else f"https://{url}", self.sites) or any(bare in text for text in self.said):
            return True
        held = self.held()
        return url in self._opened or any(
            (url in text or text == url.rstrip("/")) for value, args in held
            if not any(bare in a for a in args) for text in value)

    def found(self, asked: str) -> str:
        """The address to open, from a reference or as written; refused when nobody gave it. The front page of a site
        needs nobody to give it: where to begin when a search finds nothing."""
        held = resolve(bare(asked), self.ctx.results)
        url = held.value.strip() if held is not None and isinstance(held.value, str) else asked.strip()
        if "://" not in url:
            url = f"https://{url}"
        front = front_page(url)
        if not host_of(url) or (url.rstrip("/") != front and url not in self):
            begin = f". You may open the front page of this site, {front}, and go on from there" if front else ""
            raise KeystoneError("that address isn't one you were given",
                                fix="use the reference of a held one, e.g. {w1.results[0].url}, a link in a page you "
                                    f"read, or one the person wrote, exactly as written; to find others, search{begin}")
        return url


def shut_sites(ctx: RunContext) -> set[str]:
    """Sites that let nobody in during this question. Whoever works on it goes on without them."""
    found: set[str] = ctx.services.setdefault(SHUT_SITES, set())
    return found


def count_page(ctx: RunContext, most: int) -> None:
    """One more page read by this question. Which of a hostile page's links get opened can also tell its owner
    something, so the number is capped."""
    read: list[int] = ctx.services.setdefault(PAGES_READ, [])
    if len(read) >= most:
        raise KeystoneError(f"this question has already read {most} pages, the most it may",
                            fix="answer from what you hold, and say what is missing")
    read.append(1)


def safe_text(text: str, given: GivenAddresses) -> tuple[str, list[str]]:
    """Markdown fit to show the person, and what was taken out of it. An address nobody gave is removed, wherever
    it stands: a link keeps its label. Images become links, since a client loads an image without being asked, and
    markup that loads or runs something goes."""
    lost: list[str] = []
    removed = given.ctx.display.say(REMOVED)

    def allowed(address: str) -> bool:
        plain = re.sub(r"\s", "", html.unescape(address.strip().strip("<>")))
        return plain.startswith("#") or plain in given or _PAGE.sub("", plain) in given

    def definition(m: re.Match[str]) -> str:
        if not re.search(r"[:/\\.]", html.unescape(m["to"])) or allowed(m["to"]):
            return m[0]
        lost.append(m["to"])
        return f"{m['lead']}{removed}"

    def inline(m: re.Match[str]) -> str:
        if allowed(m["to"]):
            return m[0]
        lost.append(m["to"])
        return m["label"] or removed

    def tag(m: re.Match[str]) -> str:
        if not _LOADS.search(html.unescape(m[0])):
            return m[0]
        lost.append(m[0])
        return ""

    def bare(m: re.Match[str]) -> str:
        whole = m[0]
        if any(allowed(address) for address in _readings(whole)):
            return whole
        address = _readings(whole)[-1]
        lost.append(address)
        return removed + whole[len(address):]

    text = _DEFINITION.sub(definition, _IMAGE.sub("", text))
    text = _OUTER.sub(inline, _INLINE.sub(inline, text))
    text = _TAG.sub(tag, text)
    return _BARE.sub(bare, text), lost


def _readings(written: str) -> list[str]:
    """The address in `written` text, most of it first: closing brackets and punctuation may belong to the sentence."""
    out = [written]
    while out[-1] and (out[-1][-1] in _AFTER or out[-1][-1] in ")]}"):
        out.append(out[-1][:-1])
    return out


def safe_data(value: Any, given: GivenAddresses) -> Any:
    """`value` with `safe_text` applied to every text in it."""
    if isinstance(value, str):
        return safe_text(value, given)[0]
    if isinstance(value, list):
        return [safe_data(v, given) for v in value]
    if isinstance(value, dict):
        return {k: safe_data(v, given) for k, v in value.items()}
    return value
