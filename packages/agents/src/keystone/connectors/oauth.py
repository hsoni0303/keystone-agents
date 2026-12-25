"""Signing in at a provider's own page (OAuth 2.0: authorization code with PKCE) and renewing what it gave.

Kept to what RFC 9700 asks of a client: a `state` used once by the person who began, PKCE with S256 always, the issuer
compared when the answer names one, and secrets that only ever go to the token endpoint, never after a redirect."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from pydantic import BaseModel

from keystone.connectors.protocols import Access, OAuth
from keystone.core.connectors import OFFERS, ConnectorError, Offer, SignInAgainError
from keystone.core.http import client
from keystone.core.results import utcnow

AGAIN = frozenset({"invalid_grant", "interaction_required", "consent_required", "login_required"})
"""What a token endpoint says when only the person can help."""
EARLY = timedelta(minutes=2)
"""A token is renewed this long before it runs out."""
LASTS = 3600


class Begun(BaseModel):
    """A sign-in on its way: what has to match when it comes back."""

    state: str
    verifier: str
    redirect_url: str
    page: OAuth | None = None
    """Where it was begun, if that was looked up for it."""


def begin(config: OAuth, redirect_url: str) -> tuple[str, Begun]:
    """The address to send the person to, and what to keep until they are back."""
    begun = Begun(state=secrets.token_urlsafe(32), verifier=secrets.token_urlsafe(64), redirect_url=redirect_url)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(begun.verifier.encode()).digest()).rstrip(b"=").decode()
    scopes = [*config.base_scopes, *(s for offer in OFFERS for s in config.scopes.get(offer, ()))]
    asked = {**config.extra, "response_type": "code", "client_id": config.client_id, "redirect_uri": redirect_url,
             "state": begun.state, "code_challenge": challenge, "code_challenge_method": "S256"}
    if scopes:
        asked["scope"] = " ".join(dict.fromkeys(scopes))
    if config.resource:
        asked["resource"] = config.resource
    return f"{config.authorize_url}{'&' if '?' in config.authorize_url else '?'}{urlencode(asked)}", begun


async def finish(config: OAuth, begun: Begun, answer: Mapping[str, str], transport: httpx.AsyncBaseTransport | None
                 ) -> tuple[Access, tuple[Offer, ...]]:
    """What the code is exchanged for, and what the person granted."""
    if not hmac.compare_digest(begun.state, answer.get("state", "")):
        raise ConnectorError("this answer belongs to no sign-in", fix="begin again")
    if config.issuer and answer.get("iss", None if config.names_issuer else config.issuer) != config.issuer:
        raise ConnectorError("the answer comes from another provider than the one that was asked", fix="begin again")
    if answer.get("error") or not answer.get("code"):
        raise ConnectorError(f"the sign-in was not completed ({answer.get('error', 'no code')[:80]})",
                             fix="begin again and allow the access asked for")
    said = await _tokens(config, {"grant_type": "authorization_code", "code": answer["code"],
                                  "redirect_uri": begun.redirect_url, "code_verifier": begun.verifier}, transport)
    asked = {s for scopes in config.scopes.values() for s in scopes}
    granted = {_scope(s) for s in str(said["scope"]).split()} if said.get("scope") else {_scope(s) for s in asked}
    offers = tuple(o for o in OFFERS if o in config.scopes and {_scope(s) for s in config.scopes[o]} <= granted)
    if not offers:
        raise ConnectorError("the access asked for was not granted", fix="begin again and leave every box ticked")
    return _access(said, None, begun.page), offers


def _scope(name: str) -> str:
    """As it is compared: providers answer with or without the address in front."""
    return name.rpartition("/")[2].casefold()


async def renewed(config: OAuth, access: Access, transport: httpx.AsyncBaseTransport | None) -> Access:
    if access.refresh is None:
        raise SignInAgainError("the sign-in has run out", fix="connect the account again")
    said = await _tokens(config, {"grant_type": "refresh_token", "refresh_token": access.refresh}, transport)
    return _access(said, access.refresh, access.page)


async def revoke(config: OAuth, access: Access, transport: httpx.AsyncBaseTransport | None) -> bool:
    """Tell the provider that it is over (RFC 7009). False where it has no way to be told, or didn't take it."""
    if config.revoke_url is None:
        return False
    try:
        async with client(follow=False, transport=transport) as http:
            known, more = _client(config)
            answer = await http.post(config.revoke_url, data={"token": access.refresh or access.token, **more},
                                     headers=known)
    except httpx.HTTPError:
        return False
    return answer.is_success


def stale(access: Access) -> bool:
    return access.expires_at is not None and utcnow() + EARLY >= access.expires_at


def _access(said: dict[str, Any], refresh: str | None, page: OAuth | None) -> Access:
    try:
        lasts = int(said.get("expires_in") or LASTS)
    except (TypeError, ValueError):
        lasts = LASTS
    return Access(token=str(said["access_token"]), refresh=said.get("refresh_token") or refresh,
                  expires_at=utcnow() + timedelta(seconds=lasts), page=page)


def _client(config: OAuth) -> tuple[dict[str, str], dict[str, str]]:
    """Who we are to the token endpoint: headers, and fields of the form."""
    if config.client_secret is None:
        return {}, {"client_id": config.client_id}
    secret = config.client_secret.get_secret_value()
    if not config.secret_in_header:
        return {}, {"client_id": config.client_id, "client_secret": secret}
    pair = f"{quote(config.client_id, safe='')}:{quote(secret, safe='')}"  # RFC 6749, section 2.3.1
    return {"Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}"}, {}


async def _tokens(config: OAuth, form: dict[str, str], transport: httpx.AsyncBaseTransport | None) -> dict[str, Any]:
    """Ask the token endpoint. What it answers may hold secrets, so an error says its code and nothing more."""
    if config.resource:
        form |= {"resource": config.resource}
    known, more = _client(config)
    try:
        async with client(follow=False, transport=transport) as http:
            answer = await http.post(config.token_url, data=form | more,
                                     headers={"Accept": "application/json", **known})
            said = answer.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ConnectorError(f"the sign-in service gave no answer ({type(exc).__name__})", fix="try again later"
                             ) from None
    said = said if isinstance(said, dict) else {}
    if answer.is_success and said.get("access_token"):
        return said
    code = str(said.get("error", answer.status_code))[:80]
    if code in AGAIN:
        raise SignInAgainError(f"the sign-in no longer counts ({code})", fix="connect the account again")
    raise ConnectorError(f"the sign-in service refused ({code})", fix="try again later; if it stays, look at the "
                         "client id, its secret and the redirect address registered there")
