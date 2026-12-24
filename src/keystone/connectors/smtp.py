"""Handing a mail to an SMTP server once. Up to the moment the whole mail is on its way every failure means that
nothing was sent; from then on, only an answer says what became of it."""

from __future__ import annotations

import re
import smtplib
import ssl
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress

from keystone.connectors.protocols import Access
from keystone.core.connectors import ConnectorError, ExpiredError, UnsureError

READY, TAKEN = 354, 250


class Smtp:
    def __init__(self, server: tuple[str, int], security: str, timeout: float) -> None:
        self.server, self.security, self.timeout = server, security, timeout

    @contextmanager
    def _signed_in(self, access: Access) -> Iterator[smtplib.SMTP]:
        host, port = self.server
        smtp = smtplib.SMTP_SSL(host, port, timeout=self.timeout, context=ssl.create_default_context()) \
            if self.security == "tls" else smtplib.SMTP(host, port, timeout=self.timeout)
        try:
            if self.security == "starttls":
                smtp.starttls(context=ssl.create_default_context())
            try:
                smtp.login(access.fields["username"], access.fields["password"])
            except smtplib.SMTPAuthenticationError as exc:
                if exc.smtp_code // 100 == 4:  # busy, or a limit: the sign-in itself may be right
                    raise ConnectorError("the sending server lets nobody in at the moment", fix="try again later"
                                         ) from None
                raise ExpiredError from None
            yield smtp
            with suppress(OSError, smtplib.SMTPException):
                smtp.quit()
        finally:
            smtp.close()

    def tried(self, access: Access) -> None:
        """Sign in and leave again."""
        try:
            with self._signed_in(access):
                pass
        except (OSError, smtplib.SMTPException) as exc:
            raise _unreachable(exc) from exc

    def send(self, access: Access, sender: str, people: Sequence[str], raw: bytes) -> None:
        """To all of them or to nobody."""
        try:
            with self._signed_in(access) as smtp:
                _addressed(smtp, sender, people)
                _delivered(smtp, raw)
        except (OSError, smtplib.SMTPException) as exc:
            raise _unreachable(exc) from exc


def _addressed(smtp: smtplib.SMTP, sender: str, people: Sequence[str]) -> None:
    smtp.ehlo_or_helo_if_needed()
    code, said = smtp.mail(sender)
    if code != TAKEN:
        raise ConnectorError(f"the server refused the sender: {_words(code, said)}")
    answers = {person: smtp.rcpt(person) for person in people}
    if refused := {p: a for p, a in answers.items() if a[0] not in (TAKEN, 251)}:
        raise ConnectorError("the server refused " + "; ".join(f"{p}: {_words(*a)}" for p, a in refused.items()),
                             fix="nobody was sent it: correct the address")
    code, said = smtp.docmd("DATA")
    if code != READY:
        raise ConnectorError(f"the server refused the mail: {_words(code, said)}")


def _delivered(smtp: smtplib.SMTP, raw: bytes) -> None:
    lines = re.sub(rb"\r\n|\r|\n", b"\r\n", raw)
    try:
        smtp.send(re.sub(rb"(?m)^\.", b"..", lines).removesuffix(b"\r\n") + b"\r\n.\r\n")
        code, said = smtp.getreply()
    except (OSError, smtplib.SMTPException) as exc:
        raise UnsureError(f"the server took it and gave no answer ({type(exc).__name__})") from exc
    if code != TAKEN:
        raise ConnectorError(f"the server refused the mail: {_words(code, said)}")


def _unreachable(exc: Exception) -> ConnectorError:
    return ConnectorError(f"the sending server can't be reached or used ({type(exc).__name__})", fix="try again later")


def _words(code: int, said: bytes) -> str:
    return f"{code} {' '.join(said.decode('utf-8', 'replace').split())[:200]}"
