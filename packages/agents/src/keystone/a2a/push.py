"""Telling a caller how a task ended, at an address of its own. Only addresses the project allows it (`push_urls`), on
the public internet unless the project names its own networks; sent once."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx
from a2a.types.a2a_pb2 import StreamResponse, Task
from google.protobuf.json_format import MessageToDict

from keystone.core.errors import PermissionDeniedError
from keystone.core.http import client, origin

log = logging.getLogger("keystone.a2a")
TIMEOUT_S = 10.0


def may_push(url: str, allowed: Iterable[str]) -> bool:
    """Whether `url` is under one of the allowed addresses: the same scheme, host and port, and a path below theirs."""
    try:
        parts, where = urlsplit(url), origin(url)
    except (ValueError, httpx.InvalidURL):
        return False
    if parts.username is not None or parts.password is not None or re.search(r"(^|/)\.\.?(/|$)|%2e|\\", parts.path,
                                                                            re.IGNORECASE):
        return False
    for one in allowed:
        base = urlsplit(one)
        under = base.path.rstrip("/")
        if where == origin(one) and (
                parts.path == base.path or parts.path.startswith(f"{under}/")):
            return True
    return False


class Push:
    def __init__(self, networks: Iterable[str] = (), transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.networks = list(networks)
        self.transport = transport

    async def send(self, config: dict[str, Any], task: Task) -> bool:
        """The task as it stands, to one address. A receiver that fails is written down and not tried again: it can
        read the task."""
        headers = {"X-A2A-Notification-Token": config["token"]} if config.get("token") else {}
        signed = config.get("authentication") or {}
        if signed.get("scheme") and signed.get("credentials"):
            headers["Authorization"] = f"{signed['scheme']} {signed['credentials']}"
        try:
            async with client(timeout=TIMEOUT_S, retries=0, guard=True, allow_networks=self.networks,
                              transport=self.transport, follow=False) as http:
                answer = await http.post(config["url"], json=MessageToDict(StreamResponse(task=task)), headers=headers)
        except (httpx.HTTPError, PermissionDeniedError) as exc:
            log.warning("the end of a task could not be sent to %s: %s", urlsplit(config["url"]).hostname, exc)
            return False
        if not answer.is_success:
            log.warning("%s answered %s to the end of a task", urlsplit(config["url"]).hostname, answer.status_code)
        return answer.is_success
