"""Patient registration rules (E1-S2, E1-S3-AC3, IMP-14)."""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import AuditLog, HandoffTicket, Patient
from clinic.domain.results import ResultCode
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.services.handoff import HandoffService
from clinic.services.patients import PatientService, PhoneCheck, RegistrationOutcome
from clinic.services.tickets import TicketReason, TicketService

from .factories import make_patient

Factory = async_sessionmaker[AsyncSession]
PHONE = "+12025550150"
CONSENT = datetime(2030, 1, 1, 9, 30, tzinfo=UTC)


async def test_new_patient_is_registered_with_consent(session_factory: Factory) -> None:
    service = PatientService(session_factory)
    assert await service.check_phone(PHONE, telegram_user_id=111) == PhoneCheck.AVAILABLE
    result = await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    assert result.outcome == RegistrationOutcome.REGISTERED
    assert result.patient is not None
    assert result.patient.first_name == "Asha"
    async with session_factory() as session:
        stored = await session.scalar(select(Patient))
        audit = await session.scalar(select(AuditLog))
    assert stored is not None
    assert (stored.telegram_user_id, stored.phone, stored.full_name) == (111, PHONE, "Asha Rao")
    assert (stored.consent_at, stored.consent_source, stored.registered_via) == (CONSENT, "telegram", "bot")
    assert audit is not None
    assert (audit.action, audit.actor_type, audit.result) == (
        "patient.register",
        "patient_button",
        "REGISTERED",
    )
    assert audit.args_json == {}
    assert audit.patient_id == stored.id


async def test_lookup_by_telegram_id(session_factory: Factory) -> None:
    service = PatientService(session_factory)
    assert await service.get_by_telegram(111) is None
    await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    found = await service.get_by_telegram(111)
    assert found is not None
    assert found.full_name == "Asha Rao"


async def test_walk_in_with_same_phone_is_linked_not_duplicated(session_factory: Factory) -> None:
    async with session_factory() as session:
        walk_in = await make_patient(session, phone=PHONE, name="A Rao")
        await session.commit()
    service = PatientService(session_factory)
    assert await service.check_phone(PHONE, telegram_user_id=111) == PhoneCheck.WALK_IN_MATCH
    result = await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    assert result.outcome == RegistrationOutcome.LINKED_WALK_IN
    async with session_factory() as session:
        patients = (await session.scalars(select(Patient))).all()
    assert len(patients) == 1
    assert patients[0].id == walk_in.id
    assert (patients[0].telegram_user_id, patients[0].full_name) == (111, "Asha Rao")
    assert (patients[0].consent_at, patients[0].consent_source) == (CONSENT, "telegram")


async def test_phone_linked_to_another_telegram_account_is_not_linked(session_factory: Factory) -> None:
    async with session_factory() as session:
        owner = await make_patient(session, phone=PHONE, telegram_user_id=999)
        await session.commit()
    service = PatientService(session_factory)
    assert await service.check_phone(PHONE, telegram_user_id=111) == PhoneCheck.LINKED_ELSEWHERE
    for _ in range(2):
        result = await service.register_from_telegram(
            telegram_user_id=111, phone=PHONE, full_name="Someone Else", consented_at=CONSENT
        )
        assert result.outcome == RegistrationOutcome.LINKED_ELSEWHERE
        assert result.patient is None
    async with session_factory() as session:
        patients = (await session.scalars(select(Patient))).all()
        tickets = (await session.scalars(select(HandoffTicket))).all()
    assert [p.telegram_user_id for p in patients] == [999]
    assert [(t.patient_id, t.reason, t.status) for t in tickets] == [
        (owner.id, "registration_conflict", "open")
    ]


async def test_same_telegram_user_registering_again_gets_existing_record(session_factory: Factory) -> None:
    service = PatientService(session_factory)
    await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    assert await service.check_phone(PHONE, telegram_user_id=111) == PhoneCheck.ALREADY_YOURS
    again = await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    assert again.outcome == RegistrationOutcome.ALREADY_REGISTERED
    async with session_factory() as session:
        assert len((await session.scalars(select(Patient))).all()) == 1


async def test_deleted_patient_is_treated_as_unknown(session_factory: Factory) -> None:
    async with session_factory() as session:
        patient = await make_patient(session, telegram_user_id=111, phone=PHONE)
        await session.commit()
    async with session_factory() as session:
        stored = await session.get_one(Patient, patient.id)
        stored.deleted_at = datetime.now(UTC)
        stored.phone = None
        stored.telegram_user_id = None
        stored.full_name = "Deleted patient"
        await session.commit()
    service = PatientService(session_factory)
    assert await service.get_by_telegram(111) is None
    assert await service.check_phone(PHONE, telegram_user_id=111) == PhoneCheck.AVAILABLE
    result = await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    assert result.outcome == RegistrationOutcome.REGISTERED
    assert result.patient is not None
    assert result.patient.id != patient.id, "a deleted record must never be reactivated"


async def test_deleting_a_patient_erases_their_account_holder(session_factory: Factory) -> None:
    """Revision 0013 copied the Telegram ID to the holder, and the backfill job adds the encrypted number to
    both: the deletion must clear every copy."""
    number = {
        "phone_ct": b"sealed", "phone_bidx": bytes(32), "phone_last4": "0150",
        "enc_key_version": 1, "bidx_key_version": 1,
    }  # fmt: skip
    async with session_factory() as session:
        patient = await make_patient(session, telegram_user_id=111, phone=PHONE)
        for name, value in number.items():
            setattr(patient, name, value)
        session.add(AccountHolder(id=patient.id, telegram_user_id=111, **number))
        await session.flush()
        session.add(FamilyLink(account_holder_id=patient.id, patient_id=patient.id, relationship="self"))
        await session.commit()
    now = datetime.now(UTC)
    await PatientService(session_factory).delete_patient(patient.id, now=now)
    async with session_factory() as session:
        holder = await session.get_one(AccountHolder, patient.id)
        link = (await session.scalars(select(FamilyLink))).one()
        stored = await session.get_one(Patient, patient.id)
    for row in (holder, stored):
        assert (row.phone_ct, row.phone_bidx, row.phone_last4) == (None, None, None)
    assert (holder.telegram_user_id, holder.status, holder.erased_at) == (None, "erased", now)
    assert (link.status, link.revoked_at) == ("revoked", now)


async def test_flagging_a_phone_conflict_opens_one_ticket_for_the_owner(session_factory: Factory) -> None:
    async with session_factory() as session:
        owner = await make_patient(session, phone=PHONE, telegram_user_id=999)
        await session.commit()
    service = PatientService(session_factory)
    await service.flag_phone_conflict(PHONE)
    await service.flag_phone_conflict(PHONE)
    async with session_factory() as session:
        tickets = (await session.scalars(select(HandoffTicket))).all()
        audit = (await session.scalars(select(AuditLog))).all()
    assert [(t.patient_id, t.reason) for t in tickets] == [(owner.id, "registration_conflict")]
    assert [a.action for a in audit] == ["patient.phone_conflict", "patient.phone_conflict"]


async def test_two_accounts_registering_one_phone_at_once_link_only_one(session_factory: Factory) -> None:
    import asyncio

    service = PatientService(session_factory)
    results = await asyncio.gather(
        *(
            service.register_from_telegram(
                telegram_user_id=user_id, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
            )
            for user_id in (111, 222)
        )
    )
    outcomes = sorted(r.outcome for r in results)
    assert outcomes == [RegistrationOutcome.LINKED_ELSEWHERE, RegistrationOutcome.REGISTERED]
    async with session_factory() as session:
        assert len((await session.scalars(select(Patient))).all()) == 1


async def test_a_registration_conflict_and_a_handoff_of_the_same_patient_do_not_deadlock(
    session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new ticket waits at its foreign key for a FOR UPDATE lock of the patient. A registration that holds
    one and then opens a ticket for the same patient waits for the first ticket at the unique index."""
    service = PatientService(session_factory)
    owner = await service.register_from_telegram(
        telegram_user_id=111, phone=PHONE, full_name="Asha Rao", consented_at=CONSENT
    )
    assert owner.patient is not None
    open_or_get = TicketService.open_or_get
    handoffs: list[asyncio.Task[ResultCode]] = []

    async def after_a_handoff(
        session: AsyncSession, *, patient_id: UUID, reason: TicketReason
    ) -> tuple[ResultCode, UUID]:
        """The owner asks for staff just after the registration locked the owner's row."""
        if reason == "registration_conflict":
            handoff = asyncio.create_task(
                HandoffService(session_factory).request(patient_id, "patient_requested")
            )
            handoffs.append(handoff)
            await asyncio.wait({handoff}, timeout=5)  # it finishes, or it waits for this session's lock
        return await open_or_get(session, patient_id=patient_id, reason=reason)

    monkeypatch.setattr(TicketService, "open_or_get", staticmethod(after_a_handoff))
    registration = await service.register_from_telegram(
        telegram_user_id=222, phone=PHONE, full_name="Someone Else", consented_at=CONSENT
    )
    assert registration.outcome == RegistrationOutcome.LINKED_ELSEWHERE
    assert await asyncio.gather(*handoffs) == [ResultCode.CREATED]
    async with session_factory() as session:
        tickets = (await session.scalars(select(HandoffTicket))).all()
    assert [(ticket.patient_id, ticket.reason) for ticket in tickets] == [
        (owner.patient.id, "patient_requested")
    ]
