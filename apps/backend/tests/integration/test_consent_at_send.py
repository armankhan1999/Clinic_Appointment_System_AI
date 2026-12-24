"""Consent and opt-outs are checked again when a notice goes out, not only when it is queued (DPDP s.6(4);
E03-S06-AC6; P4-S07-AC1). A notice can wait for quiet hours, a breaker or a retry; a patient who withdraws
consent or opts out of a channel meanwhile gets nothing, and a fall-back keeps the first attempt's urgency.

Real database, tenant 1, the real Outbound and Deliveries with a recording sender. Every name, number and id
here is made up.
"""

import os
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from types import MappingProxyType
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.channels.app.channel_accounts import CREDENTIALS
from clinic.channels.app.conversations import BODY, open_conversation
from clinic.channels.app.delivery import Deliveries
from clinic.channels.app.outbound import VARIABLES, Outbound
from clinic.channels.app.ports import Delivery, SendingAccount
from clinic.channels.infra.models import ChannelAccount, ChannelOptOut, Message, MessageTemplate
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import get_settings
from clinic.db.models import Notification
from clinic.patients.infra.models import AccountHolder
from clinic.services.clinic_settings import ClinicSettingsView
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.tenancy import current_tenant

from ..unit.test_crypto import FakeKeyStore

NOON = datetime(2026, 12, 21, 6, 30, tzinfo=UTC)  # 12:00 IST, outside quiet hours
CONTACTS = {"telegram": "7001", "whatsapp": "919800000001"}
ON = MappingProxyType({"whatsapp": True, "telegram": True, "sms": True, "email": True, "web_chat": True})


@dataclass
class RecordingSender:
    sent: list[uuid.UUID] = field(default_factory=list)

    async def send(self, account: SendingAccount, delivery: Delivery) -> str:
        self.sent.append(delivery.message_id)
        return f"tg:{delivery.message_id}"


class AllChannelsOn:
    async def get(self, branch_id: uuid.UUID | None = None) -> ClinicSettingsView:
        return ClinicSettingsView(
            clinic_name="Made Up Hospital",
            phone="+910000000000",
            address="1 Made Up Road",
            staff_hours_text="9 to 5",
            tz=ZoneInfo("Asia/Kolkata"),
            emergency_number="112",
            emergency_phrases=(),
            cutoff_minutes=60,
            booking_window_days=30,
            max_upcoming_per_patient=3,
            max_per_doctor_per_day=40,
            morning_end=time(12),
            afternoon_end=time(17),
            channels=ON,
        )


@dataclass
class World:
    factory: async_sessionmaker[AsyncSession]
    crypto: Crypto
    outbound: Outbound
    sender: RecordingSender
    deliveries: Deliveries
    patient: uuid.UUID
    holder: uuid.UUID
    notice_version: uuid.UUID
    accounts: dict[str, uuid.UUID]

    async def consent(self, action: str) -> None:
        async with self.factory() as session, session.begin():
            await _tenant(session)
            await session.execute(
                text(
                    "insert into consent_records (id, patient_id, purpose, action, notice_version_id, "
                    "locale, channel, actor_kind, recorded_at) values (:id, :p, 'booking_and_reminders', :a, "
                    ":n, 'en', 'telegram', 'patient', clock_timestamp())"
                ),
                {"id": uuid.uuid7(), "p": self.patient, "a": action, "n": self.notice_version},
            )

    async def opt_out(self, channel: str) -> None:
        async with self.factory() as session, session.begin():
            await _tenant(session)
            session.add(
                ChannelOptOut(id=uuid.uuid7(), account_holder_id=self.holder, channel=channel, source="staff")
            )

    async def notice(
        self, channel: str, *, kind: str, reason: str, urgency: str, chain: list[str], status: str
    ) -> uuid.UUID:
        """A notice's message on `channel`, as notify() queues it; `status` is the message's."""
        async with UnitOfWork(self.factory, current_tenant()) as uow:
            keys = await self.crypto.keys(uow.context)
            conversation = await open_conversation(
                uow,
                keys,
                account_id=self.accounts[channel],
                branch_id=None,
                channel=channel,
                contact=CONTACTS[channel],
                account_holder_id=self.holder,
            )
            message_id = uuid.uuid7()
            sealed = keys.seal(BODY, message_id, '{"text": "Your visit is at 10:30."}')
            uow.session.add(
                Message(
                    id=message_id,
                    conversation_id=conversation,
                    direction="outbound",
                    sender_kind="system",
                    kind="text",
                    purpose="reminder" if reason == "reminder" else "notification",
                    body_ct=sealed.ciphertext,
                    enc_key_version=sealed.key_version,
                    status=status,
                    body_purge_after=NOON + timedelta(days=30),
                )
            )
            await uow.session.flush()
            notification_id = uuid.uuid7()
            variables = keys.seal(VARIABLES, notification_id, "{}")
            uow.session.add(
                Notification(
                    id=notification_id,
                    variables_ct=variables.ciphertext,
                    enc_key_version=variables.key_version,
                    patient_id=self.patient,
                    account_holder_id=self.holder,
                    kind=kind,
                    reason=reason,
                    status="sending" if status == "queued" else "failed",
                    channel=channel,
                    fallback_chain=chain,
                    message_id=message_id,
                    urgency=urgency,
                    next_attempt_at=NOON,
                    created_at=NOON,
                )
            )
        return message_id

    async def deliver(self, message_id: uuid.UUID) -> None:
        envelope = Envelope(
            event_id=uuid.uuid7(),
            type="message.queued",
            version=1,
            tenant_id=current_tenant().tenant_id,
            occurred_at=NOON,
            aggregate_type="message",
            aggregate_id=message_id,
            traceparent=None,
            payload={"message_id": str(message_id), "channel": "telegram"},
        )
        async with UnitOfWork(self.factory, current_tenant()) as uow:
            await self.deliveries.deliver(envelope, uow)

    async def fall_back(self, message_id: uuid.UUID) -> uuid.UUID | None:
        async with UnitOfWork(self.factory, current_tenant()) as uow:
            sent = await self.outbound.fall_back(uow, message_id)
            return sent.message_id if sent is not None else None

    async def state(self, message_id: uuid.UUID) -> tuple[str, str | None, str, str | None]:
        async with self.factory() as session, session.begin():
            await _tenant(session)
            message = (await session.execute(select(Message).where(Message.id == message_id))).scalar_one()
            notice = (
                await session.execute(select(Notification).where(Notification.message_id == message_id))
            ).scalar_one()
            return message.status, message.error_code, notice.status, notice.last_error

    async def fallbacks_of(self, message_id: uuid.UUID) -> list[uuid.UUID]:
        async with self.factory() as session, session.begin():
            await _tenant(session)
            rows = await session.scalars(
                select(Message.id).where(Message.fallback_of_message_id == message_id)
            )
            return list(rows)


async def _tenant(session: AsyncSession) -> None:
    """Raw SQL names no schema: the test schema and tenant 1, for this transaction only."""
    schema = get_settings().db_test_schema
    await session.execute(text("select set_config('search_path', :s, true)"), {"s": schema})
    await session.execute(
        text("select set_config('app.tenant_id', :t, true)"), {"t": str(current_tenant().tenant_id)}
    )


async def world(session_factory: async_sessionmaker[AsyncSession]) -> World:
    crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))
    patient, holder, notice_version = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    accounts = {"whatsapp": uuid.uuid7(), "telegram": uuid.uuid7()}
    keys = await crypto.keys(current_tenant())
    async with session_factory() as session, session.begin():
        await _tenant(session)
        await session.execute(
            text(
                "insert into patients (id, full_name, consent_at, consent_source, registered_via) "
                "values (:p, 'Made Up Patient', now(), 'telegram', 'bot')"
            ),
            {"p": patient},
        )
        await session.execute(
            text(
                "insert into notice_versions (id, kind, locale, version_no, body_text, body_sha256) "
                "values (:n, 'consent_text', 'en', 1, 'Made up notice', sha256('Made up notice'))"
            ),
            {"n": notice_version},
        )
        session.add(AccountHolder(id=holder, telegram_user_id=7001, preferred_locale="en"))
        for channel, account_id in accounts.items():
            token = keys.seal(CREDENTIALS, account_id, "7000000001:made-up-token-for-tests-0123456789ab")
            session.add(
                ChannelAccount(
                    id=account_id,
                    channel=channel,
                    provider="telegram" if channel == "telegram" else "meta_whatsapp_cloud",
                    external_account_id=f"made-up-{channel}",
                    status="active",
                    credentials_ct=token.ciphertext,
                    enc_key_version=token.key_version,
                )
            )
        await session.flush()
        # Telegram needs no approval from Meta: a draft text is sendable (outbound.SENDABLE).
        for purpose in ("reminder", "alert"):
            session.add(
                MessageTemplate(
                    id=uuid.uuid7(),
                    channel_account_id=accounts["telegram"],
                    name=purpose,
                    locale="en",
                    category="utility",
                    body_text="Made up notice text.",
                )
            )
    outbound = Outbound(crypto, SqlConsents(), AllChannelsOn(), clock=lambda: NOON)
    sender = RecordingSender()
    deliveries = Deliveries(crypto, outbound, {"telegram": sender}, clock=lambda: NOON)
    return World(
        session_factory, crypto, outbound, sender, deliveries, patient, holder, notice_version, accounts
    )


async def test_consent_withdrawn_after_queueing_sends_nothing_and_skips_the_notice(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    await w.consent("given")
    message_id = await w.notice(
        "telegram", kind="reminder", reason="reminder", urgency="normal", chain=["telegram"], status="queued"
    )
    await w.consent("withdrawn")  # while the notice waited
    await w.deliver(message_id)
    assert w.sender.sent == []
    assert await w.state(message_id) == ("failed", "consent_withdrawn", "skipped", "consent_withdrawn")


async def test_with_consent_still_given_the_same_notice_goes_out(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    await w.consent("given")
    message_id = await w.notice(
        "telegram", kind="reminder", reason="reminder", urgency="normal", chain=["telegram"], status="queued"
    )
    await w.deliver(message_id)
    assert w.sender.sent == [message_id]
    assert (await w.state(message_id))[0::2] == ("sent", "sent")


async def test_an_opt_out_after_queueing_stops_the_send_on_that_channel(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    message_id = await w.notice(
        "telegram", kind="reminder", reason="reminder", urgency="normal", chain=["telegram"], status="queued"
    )
    await w.opt_out("telegram")
    await w.deliver(message_id)
    assert w.sender.sent == []
    assert await w.state(message_id) == ("failed", "opted_out", "skipped", "opted_out")


async def test_an_opt_out_on_the_fallback_channel_blocks_a_non_urgent_fall_back(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    failed = await w.notice(
        "whatsapp",
        kind="reminder",
        reason="reminder",
        urgency="normal",
        chain=["whatsapp", "telegram"],
        status="failed",
    )
    await w.opt_out("telegram")
    assert await w.fall_back(failed) is None
    assert await w.fallbacks_of(failed) == []


async def test_consent_withdrawn_before_the_fall_back_blocks_it(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    await w.consent("given")
    failed = await w.notice(
        "whatsapp",
        kind="reminder",
        reason="reminder",
        urgency="normal",
        chain=["whatsapp", "telegram"],
        status="failed",
    )
    await w.consent("withdrawn")
    assert await w.fall_back(failed) is None
    assert await w.fallbacks_of(failed) == []


async def test_without_the_opt_out_the_same_fall_back_goes_out_on_telegram(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    failed = await w.notice(
        "whatsapp",
        kind="reminder",
        reason="reminder",
        urgency="normal",
        chain=["whatsapp", "telegram"],
        status="failed",
    )
    fallback = await w.fall_back(failed)
    assert fallback is not None
    assert await w.fallbacks_of(failed) == [fallback]


async def test_an_urgent_alert_still_falls_back_to_a_channel_the_person_opted_out_of(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    w = await world(session_factory)
    failed = await w.notice(
        "whatsapp",
        kind="staff_alert",
        reason="alert",
        urgency="urgent",
        chain=["whatsapp", "telegram"],
        status="failed",
    )
    await w.opt_out("telegram")
    fallback = await w.fall_back(failed)
    assert fallback is not None
    assert await w.fallbacks_of(failed) == [fallback]


@pytest.mark.parametrize("purpose", ["family_update", "rights_update"])
async def test_a_family_notice_goes_out_only_while_the_holder_is_still_linked(
    session_factory: async_sessionmaker[AsyncSession], purpose: str
) -> None:
    """Security review: a family_update notice held over quiet hours checks the family link at send, and so
    does a rights decision about a person (E02-S04-AC6), whose reason may be about them."""
    w = await world(session_factory)
    await w.consent("given")
    ended = await w.notice(
        "telegram", kind=purpose, reason=purpose, urgency="normal", chain=["telegram"], status="queued"
    )
    await w.deliver(ended)  # the holder has no active link to the person
    assert w.sender.sent == []
    assert await w.state(ended) == ("failed", "link_ended", "skipped", "link_ended")
    async with session_factory() as session, session.begin():  # no unsent text is kept
        await _tenant(session)
        kept = (
            await session.execute(
                select(Message.body_ct, Message.body_purged_at, Notification.variables_ct)
                .join(Notification, Notification.message_id == Message.id)
                .where(Message.id == ended)
            )
        ).one()
    assert (kept.body_ct, kept.body_purged_at is not None, kept.variables_ct) == (None, True, None)

    async with session_factory() as session, session.begin():
        await _tenant(session)
        await session.execute(
            text(
                "insert into family_links (id, account_holder_id, patient_id, relationship) "
                "values (:id, :h, :p, 'self')"
            ),
            {"id": uuid.uuid7(), "h": w.holder, "p": w.patient},
        )
    linked = await w.notice(
        "telegram", kind="family_update", reason="family_update", urgency="normal", chain=["telegram"],
        status="queued",
    )  # fmt: skip
    await w.deliver(linked)
    assert w.sender.sent == [linked]
