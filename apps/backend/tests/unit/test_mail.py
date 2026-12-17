"""Mail for sign-in codes: the SMTP adapter against a real socket, and the development folder (P3-S01-AC5)."""

import asyncio
import email
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from email import policy
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

from clinic.shared.mail import (
    FolderMailSender,
    Mail,
    MailUnavailableError,
    SmtpMailSender,
    mail_sender,
)

from .test_config import PRODUCTION_MAIL, make_settings

MAIL = Mail("asha@sunrise.example", "Your code", "Code 123456")


@asynccontextmanager
async def smtp_server(received: list[str], *, answers: bool = True) -> AsyncIterator[int]:
    """Enough of RFC 5321 to take one mail, or a server that accepts and then stays silent."""

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if not answers:
            await reader.read()
            writer.close()
            return
        writer.write(b"220 test ESMTP\r\n")
        in_data = False
        while line := await reader.readline():
            received.append(line.decode().rstrip("\r\n"))
            if in_data:
                in_data = line != b".\r\n"
                if not in_data:
                    writer.write(b"250 queued\r\n")
            elif line.upper().startswith(b"DATA"):
                in_data = True
                writer.write(b"354 go on\r\n")
            elif line.upper().startswith(b"QUIT"):
                writer.write(b"221 bye\r\n")
                break
            else:
                writer.write(b"250 ok\r\n")
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    async with server:
        yield server.sockets[0].getsockname()[1]


def smtp(port: int, **overrides: Any) -> SmtpMailSender:
    values: dict[str, Any] = {
        "host": "127.0.0.1",
        "port": port,
        "sender": "SlotSense AI <no-reply@slotsense.example>",
        "security": "none",
    }
    return SmtpMailSender(**(values | overrides))


def files_in(folder: Path) -> list[bytes]:
    return [file.read_bytes() for file in folder.iterdir()]


async def test_smtp_hands_the_mail_over() -> None:
    received: list[str] = []
    async with smtp_server(received) as port:
        await smtp(port).send(MAIL)
    assert "rcpt to:<asha@sunrise.example>" in received
    assert "From: SlotSense AI <no-reply@slotsense.example>" in received
    assert "Code 123456" in received


async def test_a_silent_server_times_out_and_nothing_personal_is_logged() -> None:
    with capture_logs() as logs:
        async with smtp_server([], answers=False) as port:
            started = asyncio.get_running_loop().time()
            with pytest.raises(MailUnavailableError) as caught:
                await smtp(port, timeout_seconds=0.3).send(MAIL)
            assert asyncio.get_running_loop().time() - started < 3
        with pytest.raises(MailUnavailableError):
            await smtp(port).send(MAIL)  # nobody listens any more
    shown = f"{logs}{caught.value}{MAIL!r}"
    assert [line["event"] for line in logs] == ["mail_send_failed", "mail_send_failed"]
    assert "asha" not in shown
    assert "123456" not in shown


async def test_a_line_break_in_an_address_never_becomes_a_header(tmp_path: Path) -> None:
    broken = Mail("asha@sunrise.example\nBcc: other@evil.example", "Your code", "Code 123456")
    with pytest.raises(ValueError, match=r"newline|linefeed"):
        await FolderMailSender(tmp_path, "no-reply@slotsense.example").send(broken)
    assert files_in(tmp_path) == []


async def test_development_writes_the_mail_to_the_folder(tmp_path: Path) -> None:
    folder = tmp_path / "mail"
    sender = mail_sender(make_settings(env="development", local_mail_dir=folder))
    await sender.send(MAIL)
    [content] = files_in(folder)
    message = email.message_from_bytes(content, policy=policy.default)
    assert (message["To"], message.get_content().strip()) == ("asha@sunrise.example", "Code 123456")


async def test_without_a_mail_server_other_environments_refuse_to_send() -> None:
    with pytest.raises(MailUnavailableError):
        await mail_sender(make_settings(env="test")).send(MAIL)


def test_settings_choose_smtp() -> None:
    sender = mail_sender(make_settings(**PRODUCTION_MAIL, smtp_username="u", smtp_password="long-enough-pw"))
    assert isinstance(sender, SmtpMailSender)
    assert (sender.host, sender.port, sender.security, sender.password) == (
        "smtp.example.com",
        587,
        "starttls",
        "long-enough-pw",
    )
    assert "long-enough-pw" not in repr(sender)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"env": "production"}, "SMTP_HOST is required"),
        ({"env": "production", **PRODUCTION_MAIL, "smtp_security": "none"}, "SMTP_SECURITY=none"),
        ({"smtp_host": "smtp.example.com"}, "PLATFORM_EMAIL_FROM"),
        ({**PRODUCTION_MAIL, "smtp_username": "u"}, "set together"),
        ({**PRODUCTION_MAIL, "smtp_username": "u", "smtp_password": "change-me"}, "placeholder"),
        ({"platform_email_from": "a@x.in\nBcc: b@x.in"}, "one address"),
        ({"local_mail_dir": "mail"}, "full path"),
    ],
)
def test_incomplete_mail_settings_stop_the_start(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make_settings(**overrides)
