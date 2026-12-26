"""What a site lets a reader open, by its `robots.txt` (`web.fetch.robots`), read as RFC 9309 says: the group that names
the reader or else the one for all, and in it the longest rule that fits; `allow` wins between equals."""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

Rule = tuple[bool, str]
KEPT_S = 3600.0
"""How long what a site says is not asked for again."""
MOST_SITES = 500


def rules_for(text: str, reader: str) -> list[Rule]:
    """The rules for a reader by its short name (`my-library`, without a version): whether each allows, and its path."""
    groups: dict[str, list[Rule]] = {}
    named: list[str] = []
    in_rules = False
    for line in text.splitlines():
        key, _, value = line.partition("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            named = [*(() if in_rules else named), value.lower()]
            in_rules = False
            groups.setdefault(value.lower(), [])
        elif key in ("allow", "disallow"):
            in_rules = True
            for name in named if value else ():
                groups[name].append((key == "allow", value))
    return groups.get(reader.lower(), groups.get("*", []))


def allowed(rules: list[Rule], url: str) -> bool:
    parts = urlsplit(url)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    fits = [(len(rule), allows) for allows, rule in rules if _pattern(rule).match(path)]
    return max(fits)[1] if fits else True


def _pattern(rule: str) -> re.Pattern[str]:
    whole = rule.endswith("$")
    return re.compile(".*".join(map(re.escape, rule.removesuffix("$").split("*"))) + ("$" if whole else ""), re.DOTALL)


class Robots:
    """Asks each site once an hour. `get` gives the status and text of an address, None where nobody answers."""

    def __init__(self, reader: str, get: Callable[[str], Awaitable[tuple[int, str] | None]]) -> None:
        self.reader = reader.split("/", maxsplit=1)[0].strip()
        self.get = get
        self._known: dict[str, tuple[float, list[Rule]]] = {}

    async def allow(self, url: str) -> bool:
        parts = urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        at, rules = self._known.get(site, (0.0, []))
        if site not in self._known or time.monotonic() - at > KEPT_S:
            rules = await self._read(site)
            while len(self._known) >= MOST_SITES:
                self._known.pop(next(iter(self._known)))
            self._known[site] = time.monotonic(), rules
        return allowed(rules, url)

    async def _read(self, site: str) -> list[Rule]:
        """A site without the file lets everybody in; one that fails to say lets nobody in for now."""
        answer = await self.get(f"{site}/robots.txt")
        if answer is None or answer[0] >= 500:
            return [(False, "/")]
        return rules_for(answer[1], self.reader) if answer[0] < 400 else []
