"""How busy a model server is, from vLLM's `/metrics`: the requests it runs and the ones waiting there."""

from __future__ import annotations

import logging
from collections.abc import Callable

import httpx

log = logging.getLogger("keystone.models")

READ_TIMEOUT_S = 3.0
"""Short: a call waits for this look, and a server that is slow to say how busy it is, is busy."""


def requests_on(text: str, label: str | None = None) -> tuple[float, float] | None:
    """(running, waiting) summed over the lines that carry `label`; None when the page counts no requests."""
    found: dict[str, float] = {}
    for line in text.splitlines():
        for what in ("running", "waiting"):
            if line.startswith(f"vllm:num_requests_{what}") and (not label or label in line):
                found[what] = found.get(what, 0.0) + float(line.rsplit(" ", 1)[1])
    return (found.get("running", 0.0), found.get("waiting", 0.0)) if "running" in found else None


def busy_check(base_url: str, busy_at: int, label: str | None = None) -> Callable[[], bool]:
    """A function that says whether the server has requests waiting or runs `busy_at` or more. A server whose load
    can't be read counts as busy: the few calls that may still go do no harm."""
    url = base_url.rstrip("/").removesuffix("/v1") + "/metrics"
    said = False

    def busy() -> bool:
        nonlocal said
        try:
            load = requests_on(httpx.get(url, timeout=READ_TIMEOUT_S).raise_for_status().text, label)
        except (httpx.HTTPError, ValueError):
            load = None
        if load is None and not said:
            log.info("%s doesn't say how busy it is: it is taken to be busy", url)
        said = load is None
        return load is None or load[1] > 0 or load[0] >= busy_at

    return busy
