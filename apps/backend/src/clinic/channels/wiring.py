"""The channels context's services for a process: the outbound service, the channel adapters and the
delivery handlers (backend LLD 6.8, 10.1)."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.channel_accounts import ChannelAccounts, SqlRouteLookup
from clinic.channels.app.delivery import Deliveries
from clinic.channels.app.inbox import Inbox
from clinic.channels.app.outbound import Outbound
from clinic.channels.app.ports import ChannelSender, NotConnectedSender
from clinic.channels.app.templates import Templates
from clinic.channels.infra.telegram import TelegramBotApi, TelegramSender
from clinic.channels.infra.whatsapp.cloud import WhatsAppCloudSender
from clinic.channels.infra.whatsapp.templates import WhatsAppTemplateApi
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import AppRoleSettings
from clinic.services.availability import utc_now
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.crypto import Crypto
from clinic.shared.ports import AuditWriter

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


@dataclass(frozen=True, slots=True)
class StaffChannels:
    """What the staff API serves: channel accounts and the inbox (E03-S01, E03-S08, E10-S07)."""

    accounts: ChannelAccounts
    inbox: Inbox
    templates: Templates
    closers: tuple[Closer, ...]


def staff_channels(
    settings: AppRoleSettings,
    sessions: async_sessionmaker[AsyncSession],
    crypto: Crypto,
    audit: AuditWriter,
    cursor_secret: bytes,
    *,
    clock: Callable[[], datetime] = utc_now,
) -> StaffChannels:
    telegram = TelegramBotApi(settings.telegram_api_base_url)
    outbound = Outbound(crypto, SqlConsents(), ClinicSettingsService(sessions), clock=clock)
    accounts = ChannelAccounts(
        sessions,
        crypto,
        audit,
        telegram,
        SqlRouteLookup(settings.db_platform_schema),
        webhook_keys=settings.telegram_webhook_keys,
        hooks_base_url=settings.hooks_base_url,
        clock=clock,
    )
    inbox = Inbox(sessions, crypto, outbound, audit, cursor_secret, clock=clock)
    meta = WhatsAppTemplateApi(settings.meta_graph_base_url, settings.meta_graph_api_version)
    templates = Templates(sessions, audit, crypto=crypto, meta=meta, clock=clock)
    return StaffChannels(accounts, inbox, templates, (telegram.aclose, meta.aclose))
