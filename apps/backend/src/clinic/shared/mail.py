"""Transactional mail: the port, the SMTP adapter, and a folder in place of a mail server in development.

Neither an address nor a text is ever logged: sign-in codes and invitation links travel in them.
"""

import asyncio
import smtplib
import ssl
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Literal, Protocol

import structlog

from clinic.config import MailSettings
from clinic.shared.observability import safe_exception_fields

log = structlog.get_logger(__name__)

type SmtpSecurity = Literal["starttls", "tls", "none"]


class MailUnavailableError(Exception):
    """The mail was not handed over; the message never holds the address or the server's answer."""


@dataclass(frozen=True, slots=True)
class Mail:
    to: str = field(repr=False)
    subject: str
    text: str = field(repr=False)


class MailSender(Protocol):
    async def send(self, mail: Mail) -> None:
        """Hand one mail over, or raise `MailUnavailableError`."""
        ...


def _domain(sender: str) -> str:
    return sender.rpartition("@")[2].rstrip("> ") or "localhost"


def _message(mail: Mail, sender: str) -> EmailMessage:
    # EmailMessage refuses a line break in a header, so an address can never add one of its own.
    message = EmailMessage()
    message["From"] = sender
    message["To"] = mail.to
    message["Subject"] = mail.subject
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=_domain(sender))
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(mail.text)
    return message


@dataclass(frozen=True, slots=True)
class SmtpMailSender:
    host: str
    port: int
    sender: str
    security: SmtpSecurity
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    timeout_seconds: float = 5.0

    async def send(self, mail: Mail) -> None:
        try:
            # The socket timeout covers each step; this covers a server that answers every step slowly.
            async with asyncio.timeout(self.timeout_seconds):
                await asyncio.to_thread(self._send, _message(mail, self.sender))
        except (OSError, smtplib.SMTPException, ValueError) as exc:  # TimeoutError and SSLError are OSErrors
            log.error("mail_send_failed", **safe_exception_fields(exc))
            raise MailUnavailableError("the mail server did not take the message") from None

    def _send(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        # Our name in EHLO. Left out, smtplib asks DNS for this machine's own name, which can take seconds.
        name, timeout = _domain(self.sender), self.timeout_seconds
        client = (
            smtplib.SMTP_SSL(self.host, self.port, name, timeout=timeout, context=context)
            if self.security == "tls"
            else smtplib.SMTP(self.host, self.port, name, timeout=timeout)
        )
        with client:
            if self.security == "starttls":
                client.starttls(context=context)
            if self.username is not None and self.password is not None:
                client.login(self.username, self.password)
            client.send_message(message)


@dataclass(frozen=True, slots=True)
class FolderMailSender:
    """Development only: one .eml file per mail in a folder that git ignores."""

    folder: Path
    sender: str

    async def send(self, mail: Mail) -> None:
        content = bytes(_message(mail, self.sender))
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        try:
            await asyncio.to_thread(self._write, self.folder / f"{stamp}-{uuid.uuid4().hex[:8]}.eml", content)
        except OSError as exc:
            log.error("mail_send_failed", **safe_exception_fields(exc))
            raise MailUnavailableError("the mail folder could not be written") from None

    def _write(self, path: Path, content: bytes) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


class NoMailSender:
    """No mail server is configured: every send fails, so a sign-in says it is unavailable."""

    async def send(self, mail: Mail) -> None:
        log.error("mail_not_configured")
        raise MailUnavailableError("no mail server is configured")


def mail_sender(settings: MailSettings) -> MailSender:
    sender = settings.platform_email_from
    if settings.smtp_host is not None and sender is not None:
        password = settings.smtp_password
        return SmtpMailSender(
            host=settings.smtp_host,
            port=settings.smtp_port,
            sender=sender,
            security=settings.smtp_security,
            username=settings.smtp_username,
            password=password.get_secret_value() if password is not None else None,
            timeout_seconds=settings.smtp_timeout_seconds,
        )
    if settings.env == "development":
        return FolderMailSender(settings.local_mail_dir, sender or "SlotSense AI <no-reply@localhost>")
    return NoMailSender()
