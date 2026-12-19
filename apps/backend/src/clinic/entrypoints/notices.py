"""Clinic notices (E4-S4) in the worker: the handler of `notification.queued` and the Telegram bot that sends
them (P4-S01-T05; backend LLD 8.4, queue `notifications`).

Until channel accounts exist (LLD 10.3) the only bot is tenant 1's, from TELEGRAM_BOT_TOKEN. Another tenant's
patients do not use that bot, so their notices fail like any notice that cannot be delivered, and after the
third attempt staff are asked to call the patient (E4-S4-AC2).
"""

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID

import structlog
from pydantic import SecretStr
from telegram import Bot
from telegram.request import HTTPXRequest

from clinic.bot.telegram_send import TelegramSender
from clinic.db.session import make_session_factory
from clinic.domain.messages import Reply
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.notifications import NotificationService
from clinic.services.reminders import DeliveryError, MessageSender
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.events import NOTIFICATION_QUEUED
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription
from clinic.shared.tenancy import TENANT_1_ID, current_tenant

log = structlog.get_logger(__name__)

# The handler's transaction stays open while Telegram answers, and clinic_app ends one idle for 30 s.
SEND_LIMIT_S: Final = 20.0


class TenantOneSender:
    """Sends with tenant 1's bot, within SEND_LIMIT_S; anything else is a DeliveryError."""

    def __init__(self, sender: MessageSender, *, limit_s: float = SEND_LIMIT_S) -> None:
        self._sender = sender
        self._limit_s = limit_s

    async def send(self, chat_id: int, reply: Reply) -> None:
        if current_tenant().tenant_id != TENANT_1_ID:
            log.warning("notice_without_channel")
            raise DeliveryError("this tenant has no Telegram bot yet")
        try:
            async with asyncio.timeout(self._limit_s):
                await self._sender.send(chat_id, reply)
        except TimeoutError:
            raise DeliveryError("Telegram did not answer in time") from None


class ClinicNotices:
    """The handler of `notification.queued`. It is listed before the worker reaches its database, so `connect`
    gives it the service that sends before the first message."""

    def __init__(self) -> None:
        self._service: NotificationService | None = None

    @property
    def subscription(self) -> Subscription:
        return Subscription(
            "channels.send_clinic_notice", "notifications", (NOTIFICATION_QUEUED,), self._send
        )

    def connect(self, service: NotificationService) -> None:
        self._service = service

    async def _send(self, envelope: Envelope, _uow: UnitOfWork) -> None:
        if self._service is None:
            raise RuntimeError("clinic notices were not connected to their service")
        await self._service.drain(UUID(str(envelope.payload["notification_id"])))


@dataclass(frozen=True, slots=True)
class TelegramNotices:
    service: NotificationService
    close: Callable[[], Coroutine[Any, Any, None]]


def telegram_notices(token: SecretStr, router: DbRouter) -> TelegramNotices:
    """The service that sends clinic notices with tenant 1's bot. The bot is not initialised, which would ask
    Telegram for its name: a worker starts while Telegram is away, and a send then fails and is retried."""
    request = HTTPXRequest()
    bot = Bot(token.get_secret_value(), request=request, get_updates_request=request)
    sessions = make_session_factory(router.engine_for(POOLED_ROUTE))
    sender = TenantOneSender(TelegramSender(bot))
    return TelegramNotices(
        NotificationService(sessions, ClinicSettingsService(sessions), sender), request.shutdown
    )
