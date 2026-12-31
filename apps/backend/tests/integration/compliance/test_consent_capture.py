"""WhatsApp consent before the assistant asks anything (E02-S02-AC1, AC2; D-93): a new contact gets the
hospital's privacy notice, 'I agree' writes the ledger row on the number's account holder, surveys are a
consent of their own, and the notification service sends no survey without it. A blocked account (or one
paused by an approved erasure, E02-S06) is told it is closed on WhatsApp and Telegram, and the assistant does
not run for it.

Real database (the builder's test schema set), the real ChatPrivacy, Registry and Outbound. Every name, number
and id here is made up.
"""

import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.assistant.app.privacy import AGREE, SURVEY_NO, SURVEY_YES, ChatPrivacy, Handled
from clinic.channels.app.channel_accounts import CREDENTIALS
from clinic.channels.app.conversations import open_conversation
from clinic.channels.app.outbound import Notice, Outbound
from clinic.channels.infra.models import ChannelAccount, Conversation
from clinic.compliance.app.notices import Notices
from clinic.compliance.app.privacy_mail import PrivacyMail
from clinic.compliance.app.rights import DUE, RightsRequests
from clinic.compliance.infra.consents import SqlConsents
from clinic.compliance.infra.models import ConsentRecord, RightsRequest, RightsRequestEvent
from clinic.patients.app.registry import Registry
from clinic.shared.crypto import Crypto, LocalKeyWrapper
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from ...unit.test_crypto import FakeKeyStore
from ..test_consent_at_send import AllChannelsOn
from .test_privacy_settings import (
    DPO_PERMISSIONS,
    ORIGIN,
    STEP_UP,
    KeptAudit,
    KeptMail,
    in_test_schema,
    principal,
    staff,
)

Factory = async_sessionmaker[AsyncSession]
NOTICE_TEXT = "Made Up Hospital keeps your name, number and visits to book and remind you."


async def publish(sessions: Factory, body: str) -> uuid.UUID:
    email = f"dpo-{secrets.token_hex(4)}@hospital.example"
    dpo = principal(await staff(sessions, email), "dpo", DPO_PERMISSIONS)
    notices = Notices(sessions, KeptAudit(), PrivacyMail(KeptMail()), step_up_max_age=STEP_UP)
    draft = await notices.draft(dpo, "privacy_notice", "en", body, ORIGIN)
    return (await notices.publish(dpo, draft.id, ORIGIN)).id


class Chat:
    """One new contact writing to the hospital's WhatsApp number, or to its Telegram bot."""

    def __init__(self, sessions: Factory, channel: str = "whatsapp", contact: str | None = None) -> None:
        self.sessions = sessions
        self.crypto = Crypto(FakeKeyStore(), LocalKeyWrapper(os.urandom(32)))
        self.audit = KeptAudit()
        self.consents = SqlConsents()
        self.privacy = ChatPrivacy(
            self.crypto, self.consents, RightsRequests(sessions, self.audit), self.audit, Registry()
        )
        self.channel = channel
        self.wa_id = contact or f"9198{secrets.randbelow(10**8):08d}"
        self.conversation_id = uuid.uuid7()  # set by open()

    async def open(self) -> None:
        account_id = uuid.uuid7()
        async with UnitOfWork(self.sessions, current_tenant()) as uow:
            keys = await self.crypto.keys(uow.context)
            token = keys.seal(CREDENTIALS, account_id, "made-up-token-for-tests-0123456789abcdef")
            uow.session.add(
                ChannelAccount(
                    id=account_id,
                    channel=self.channel,
                    provider="meta_whatsapp_cloud" if self.channel == "whatsapp" else "telegram",
                    external_account_id=f"made-up-{account_id}",
                    status="active",
                    credentials_ct=token.ciphertext,
                    enc_key_version=token.key_version,
                )
            )
            await uow.session.flush()
            self.conversation_id = await open_conversation(
                uow, keys, account_id=account_id, branch_id=None, channel=self.channel, contact=self.wa_id
            )
            conversation = await uow.session.get(Conversation, self.conversation_id)
            assert conversation is not None
            conversation.service_window_ends_at = datetime.now(UTC) + timedelta(hours=24)  # they just wrote

    async def say(self, action: str | None = None) -> Handled | None:
        async with UnitOfWork(self.sessions, current_tenant()) as uow:
            conversation = await uow.session.get(Conversation, self.conversation_id)
            assert conversation is not None
            return await self.privacy.consent_gate(uow, conversation, action, "en", {})

    async def holder(self) -> uuid.UUID | None:
        async with UnitOfWork(self.sessions, current_tenant()) as uow:
            conversation = await uow.session.get(Conversation, self.conversation_id)
            return conversation.account_holder_id if conversation is not None else None

    async def ledger(self, holder_id: uuid.UUID) -> list[ConsentRecord]:
        async with UnitOfWork(self.sessions, current_tenant()) as uow:
            rows = await uow.session.scalars(
                select(ConsentRecord)
                .where(ConsentRecord.account_holder_id == holder_id)
                .order_by(ConsentRecord.recorded_at)
            )
            return list(rows)


def buttons(handled: Handled) -> list[str]:
    return [button["payload"] for say in handled.replies for row in say.buttons for button in row]


async def test_ac1_the_notice_comes_first_and_i_agree_records_the_consent_on_the_numbers_holder(
    session_factory: Factory,
) -> None:
    version = await publish(session_factory, NOTICE_TEXT)
    chat = Chat(session_factory)
    await chat.open()

    first = await chat.say()
    assert first is not None
    assert first.outcome == "privacy.notice_shown"
    assert first.replies[0].text == NOTICE_TEXT
    assert AGREE + str(version) in buttons(first)
    assert await chat.holder() is None  # nothing is stored about the contact before they agree

    # The next message before agreeing gets the reminder, not the whole notice again.
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        outbound = Outbound(chat.crypto, chat.consents, AllChannelsOn())
        for say in first.replies:
            await outbound.reply(
                uow, chat.conversation_id, say.text, sender_kind="agent", actions=say.buttons
            )
    again = await chat.say()
    assert again is not None
    assert again.outcome == "privacy.notice_reminded"

    # A tap on a version that is no longer published records nothing and shows the current one.
    stale = await chat.say(AGREE + str(uuid.uuid7()))
    assert stale is not None
    assert stale.outcome in {"privacy.notice_shown", "privacy.notice_reminded"}
    assert await chat.holder() is None

    agreed = await chat.say(AGREE + str(version))
    assert agreed is not None
    assert agreed.outcome == "privacy.consent_given"
    holder_id = await chat.holder()
    assert holder_id is not None
    [row] = await chat.ledger(holder_id)
    assert (row.purpose, row.action, row.notice_version_id, row.locale) == (
        "booking_and_reminders",
        "given",
        version,
        "en",
    )
    assert (row.channel, row.actor_kind, row.patient_id) == ("whatsapp", "patient", None)
    assert row.recorded_at.utcoffset() == timedelta(0)  # stored in UTC
    assert [entry.action for entry in chat.audit.entries] == ["consent.recorded"]

    assert await chat.say() is None  # from now on the assistant answers
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        found = await Registry().find_by_phone(
            uow.session, await chat.crypto.keys(uow.context), "+" + chat.wa_id
        )
    assert found is not None
    assert found.holder_id == holder_id


async def test_ac2_surveys_are_a_consent_of_their_own_and_none_goes_out_without_it(
    session_factory: Factory,
) -> None:
    version = await publish(session_factory, NOTICE_TEXT)
    chat = Chat(session_factory)
    await chat.open()
    agreed = await chat.say(AGREE + str(version))
    assert agreed is not None
    assert SURVEY_YES + str(version) in buttons(agreed)
    holder_id = await chat.holder()
    assert holder_id is not None
    outbound = Outbound(chat.crypto, chat.consents, AllChannelsOn())

    async def survey_refusal() -> str | None:
        async with UnitOfWork(session_factory, current_tenant()) as uow:
            sent = await outbound.notify(uow, Notice(purpose="survey", account_holder_id=holder_id))
            return sent.skip_reason

    declined = await chat.say(SURVEY_NO)
    assert declined is not None
    assert declined.outcome == "privacy.survey_declined"
    assert [row.purpose for row in await chat.ledger(holder_id)] == ["booking_and_reminders"]
    assert await survey_refusal() == "consent_withdrawn"  # booking only: no optional message

    given = await chat.say(SURVEY_YES + str(version))
    assert given is not None
    assert given.outcome == "privacy.survey_given"
    survey = [row for row in await chat.ledger(holder_id) if row.purpose == "survey"]
    assert [(row.action, row.actor_kind, row.evidence_ref) for row in survey] == [
        ("given", "patient", "chat:adult_self_declared")
    ]
    assert await survey_refusal() != "consent_withdrawn"  # consent passes; template and channel decide


async def test_a_contact_whose_own_record_is_a_child_is_not_offered_surveys(session_factory: Factory) -> None:
    version = await publish(session_factory, NOTICE_TEXT)
    chat = Chat(session_factory)
    await chat.open()
    person_id = uuid.uuid7()
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        holder = await Registry().register_verified_phone(
            uow.session, await chat.crypto.keys(uow.context), "+" + chat.wa_id
        )
        await in_test_schema(uow)
        await uow.session.execute(
            text(
                "insert into patients (id, full_name, date_of_birth, registered_via) "
                "values (:id, 'Made Up Child', current_date - interval '10 years', 'staff')"
            ),
            {"id": person_id},
        )
        await uow.session.execute(
            text(
                "insert into family_links (account_holder_id, patient_id, relationship) "
                "values (:holder, :person, 'self')"
            ),
            {"holder": holder.holder_id, "person": person_id},
        )
    agreed = await chat.say(AGREE + str(version))
    assert agreed is not None
    assert agreed.outcome == "privacy.consent_given"
    assert not any(payload.startswith(SURVEY_YES) for payload in buttons(agreed))
    refused = await chat.say(SURVEY_YES + str(version))
    assert refused is not None
    assert refused.outcome == "privacy.survey_refused"
    assert [row.purpose for row in await chat.ledger(holder.holder_id)] == ["booking_and_reminders"]


async def test_e02_s04_ac1_ac2_send_me_my_data_logs_a_request_that_waits_for_the_otp_check(
    session_factory: Factory,
) -> None:
    chat = Chat(session_factory)
    await chat.open()
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        conversation = await uow.session.get(Conversation, chat.conversation_id)
        assert conversation is not None
        mention = await chat.privacy.data_request(
            uow, conversation, "Please don't share my data", None, "en", ZoneInfo("Asia/Kolkata")
        )
        asked = await chat.privacy.data_request(
            uow, conversation, "Send me my data, please", None, "en", ZoneInfo("Asia/Kolkata")
        )
    assert mention is None  # a sentence about data goes to the assistant
    assert asked is not None
    assert asked.outcome == "privacy.rights_request"
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        row = await uow.session.scalar(
            select(RightsRequest)
            .join(RightsRequestEvent, RightsRequestEvent.rights_request_id == RightsRequest.id)
            .where(RightsRequestEvent.note == f"conversation:{chat.conversation_id}")
        )
    assert row is not None
    assert (row.kind, row.channel, row.status) == ("access", "whatsapp", "awaiting_verification")
    assert row.due_at - row.received_at == DUE
    assert row.reference in asked.replies[0].text


async def _set_status(sessions: Factory, holder_id: uuid.UUID, status: str) -> None:
    async with UnitOfWork(sessions, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text("update account_holders set status = :status where id = :id"),
            {"id": holder_id, "status": status},
        )


async def test_e02_s06_a_closed_account_is_told_so_on_telegram_and_whatsapp(session_factory: Factory) -> None:
    user, holder_id = 7_000_000_000 + secrets.randbelow(10**9), uuid.uuid7()
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        await in_test_schema(uow)
        await uow.session.execute(
            text("insert into account_holders (id, telegram_user_id, status) values (:id, :user, 'blocked')"),
            {"id": holder_id, "user": user},
        )
    telegram = Chat(session_factory, "telegram", str(user))
    await telegram.open()

    closed = await telegram.say()  # found by the Telegram user id: no conversation link is needed
    assert closed is not None
    assert closed.outcome == "privacy.account_closed"
    assert await telegram.holder() is None  # and none is made

    await _set_status(session_factory, holder_id, "active")
    assert await telegram.say() is None  # an open account on Telegram: the assistant answers, no notice

    version = await publish(session_factory, NOTICE_TEXT)
    whatsapp = Chat(session_factory)
    await whatsapp.open()
    agreed = await whatsapp.say(AGREE + str(version))
    assert agreed is not None
    linked = await whatsapp.holder()
    assert linked is not None
    await _set_status(session_factory, linked, "blocked")  # as an approved erasure pauses it

    paused = await whatsapp.say()
    assert paused is not None
    assert paused.outcome == "privacy.account_closed"
    assert buttons(paused) == []  # not even the staff handoff: nothing new is kept about them
