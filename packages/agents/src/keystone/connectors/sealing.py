"""What opens people's accounts, encrypted at rest. Each connection has a key of its own, derived from the server's
(HKDF-SHA256) for that owner and that id, so what is sealed for one opens nothing when it is put under another."""

from __future__ import annotations

import base64
import secrets
from collections.abc import Sequence

from pydantic import SecretStr

from keystone.core.connectors import ConnectorError
from keystone.core.errors import ConfigError, require_extra

SHORTEST_KEY = 32


class Sealer:
    """`keys`: the first one seals; the others still open what they sealed before, until `rotate` has been run."""

    def __init__(self, keys: Sequence[SecretStr] = ()) -> None:
        if any(len(k.get_secret_value()) < SHORTEST_KEY for k in keys):
            raise ConfigError(f"a key under connectors.keys has {SHORTEST_KEY} characters or more",
                              fix="make one with `openssl rand -base64 32` and name it as env:NAME")
        self._keys = [k.get_secret_value().encode() for k in keys] or [secrets.token_bytes(32)]
        """With none given, one that lasts as long as this process, as what it seals does."""

    def _box(self, purpose: str) -> object:
        fernet = require_extra("cryptography.fernet", "connectors")
        hashes = require_extra("cryptography.hazmat.primitives.hashes", "connectors")
        hkdf = require_extra("cryptography.hazmat.primitives.kdf.hkdf", "connectors")

        def derived(key: bytes) -> bytes:
            made = hkdf.HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=f"keystone {purpose}".encode())
            return base64.urlsafe_b64encode(made.derive(key))

        return fernet.MultiFernet([fernet.Fernet(derived(key)) for key in self._keys])

    def seal(self, text: str, purpose: str) -> str:
        return self._box(purpose).encrypt(text.encode()).decode()  # type: ignore[attr-defined, no-any-return]

    def open(self, sealed: str, purpose: str) -> str:
        fernet = require_extra("cryptography.fernet", "connectors")
        try:
            return self._box(purpose).decrypt(sealed.encode()).decode()  # type: ignore[attr-defined, no-any-return]
        except fernet.InvalidToken as exc:
            raise ConnectorError("none of the keys under connectors.keys opens this account", fix=(
                "put back the key it was sealed with, or connect the account again")) from exc
