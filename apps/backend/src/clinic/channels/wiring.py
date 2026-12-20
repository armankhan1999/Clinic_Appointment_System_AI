"""The channels context's services for a process: the outbound service, the channel adapters and the
delivery handlers (backend LLD 6.8, 10.1)."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.delivery import Deliveries
from clinic.channels.app.outbound import Outbound
from clinic.channels.app.ports import ChannelSender, NotConnectedSender
from clinic.channels.infra.telegram import TelegramBotApi, TelegramSender
from clinic.channels.infra.whatsapp.cloud import WhatsAppCloudSender
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import AppRoleSettings
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.crypto import Crypto

type Closer = Callable[[], Coroutine[Any, Any, None]]


@dataclass(frozen=True, slots=True)
class ChannelServices:
    outbound: Outbound
    deliveries: Deliveries
    telegram: TelegramBotApi
    closers: tuple[Closer, ...]


def channel_services(
    settings: AppRoleSettings, sessions: async_sessionmaker[AsyncSession], crypto: Crypto
) -> ChannelServices:
    telegram = TelegramBotApi(settings.telegram_api_base_url)
    whatsapp = WhatsAppCloudSender(settings.meta_graph_base_url, settings.meta_graph_api_version)
    outbound = Outbound(crypto, SqlConsents(), ClinicSettingsService(sessions))
    # SMS waits for the provider of decision BE-22, email for SES (BE-23): until then each fails over.
    senders: dict[str, ChannelSender] = {
        "telegram": TelegramSender(telegram),
        "whatsapp": whatsapp,
        "sms": NotConnectedSender(),
        "email": NotConnectedSender(),
    }
    return ChannelServices(
        outbound=outbound,
        deliveries=Deliveries(crypto, outbound, senders),
        telegram=telegram,
        closers=(telegram.aclose, whatsapp.aclose),
    )
