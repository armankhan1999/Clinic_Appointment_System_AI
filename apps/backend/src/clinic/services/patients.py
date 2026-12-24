"""Patient identity and Telegram registration (E1-S2, E1-S3, IMP-14).

Patient rows are locked FOR NO KEY UPDATE: see the lock order in services/booking.py.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Appointment, Patient
from clinic.domain.patients import first_name
from clinic.patients.app.chain_record import DEFAULT_RECORD_GROUP
from clinic.patients.app.phone_index import PhoneIndex
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.payments.app.ending import end_open_intents
from clinic.services.audit import AuditService
from clinic.services.tickets import TicketService
from clinic.shared.db import tenant_session


@dataclass(frozen=True)
class PatientView:
    id: UUID
    full_name: str
    # None for a record whose number is held only sealed (another record group has it in plain text).
    phone: str | None
    telegram_user_id: int | None

    @property
    def first_name(self) -> str:
        return first_name(self.full_name)


class PhoneCheck(StrEnum):
    AVAILABLE = "AVAILABLE"
    WALK_IN_MATCH = "WALK_IN_MATCH"
    LINKED_ELSEWHERE = "LINKED_ELSEWHERE"
    ALREADY_YOURS = "ALREADY_YOURS"


class RegistrationOutcome(StrEnum):
    REGISTERED = "REGISTERED"
    LINKED_WALK_IN = "LINKED_WALK_IN"
    LINKED_ELSEWHERE = "LINKED_ELSEWHERE"
    ALREADY_REGISTERED = "ALREADY_REGISTERED"


@dataclass(frozen=True)
class RegistrationResult:
    outcome: RegistrationOutcome
    patient: PatientView | None


def _view(patient: Patient, phone: str | None = None) -> PatientView:
    """`phone`: the number the patient just gave, for a record that holds it sealed only."""
    if patient.full_name is None:
        raise ValueError("a patient of the Phase 1 clinic always has a name")
    return PatientView(patient.id, patient.full_name, patient.phone or phone, patient.telegram_user_id)


async def _erase_own_account_holder(session: AsyncSession, patient_id: UUID, now: datetime) -> None:
    """The holder made from this patient (revision 0013) has a copy of their Telegram ID and, once the
    backfill job has run, of their number: the promise of /deletemydata covers both."""
    own = select(FamilyLink.account_holder_id).where(
        FamilyLink.patient_id == patient_id, FamilyLink.relationship == "self", FamilyLink.status == "active"
    )
    contact = dict.fromkeys(
        ("telegram_user_id", "phone_ct", "phone_bidx", "phone_last4", "phone_verified_at", "display_name",
         "whatsapp_wa_id_ct", "whatsapp_wa_id_bidx", "email_ct", "email_bidx", "email_verified_at")
    )  # fmt: skip
    await session.execute(
        update(AccountHolder)
        .where(AccountHolder.id.in_(own), AccountHolder.status != "erased")
        .values(**contact, status="erased", erased_at=now)
    )
    await session.execute(
        update(FamilyLink)
        .where(FamilyLink.patient_id == patient_id, FamilyLink.status == "active")
        .values(status="revoked", revoked_at=now)
    )


def _phone_check(owner: Patient | None, telegram_user_id: int) -> PhoneCheck:
    if owner is None:
        return PhoneCheck.AVAILABLE
    if owner.telegram_user_id is None:
        return PhoneCheck.WALK_IN_MATCH
    if owner.telegram_user_id == telegram_user_id:
        return PhoneCheck.ALREADY_YOURS
    return PhoneCheck.LINKED_ELSEWHERE


def _audit(session: AsyncSession, patient_id: UUID, outcome: RegistrationOutcome) -> None:
    AuditService.record(
        session,
        actor_type="patient_button",
        actor_id=None,
        action="patient.register",
        args={},
        result=outcome,
        patient_id=patient_id,
        latency_ms=None,
    )


# Telegram registrations have no branch: they are records of the default group (E01-S07), and the bot finds
# a number only there.
BOT_GROUPS: Final = (DEFAULT_RECORD_GROUP,)


class PatientService:
    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], phones: PhoneIndex | None = None
    ) -> None:
        self._session_factory = session_factory
        self._phones = phones or PhoneIndex(None)

    async def get_by_telegram(self, telegram_user_id: int) -> PatientView | None:
        async with tenant_session(self._session_factory) as session:
            patient = await session.scalar(
                select(Patient).where(
                    Patient.telegram_user_id == telegram_user_id, Patient.deleted_at.is_(None)
                )
            )
        return _view(patient) if patient else None

    async def check_phone(self, phone: str, *, telegram_user_id: int) -> PhoneCheck:
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            owner = await session.scalar(
                select(Patient)
                .where(PhoneIndex.matches(keys, phone, BOT_GROUPS), Patient.deleted_at.is_(None))
                .order_by(Patient.phone.is_(None), Patient.id)  # the Phase 1 record first
            )
        return _phone_check(owner, telegram_user_id)

    async def register_from_telegram(
        self, *, telegram_user_id: int, phone: str, full_name: str, consented_at: datetime
    ) -> RegistrationResult:
        """Create or link the patient in one transaction; nothing is stored before this call (E1-S3-AC2)."""
        try:
            return await self._register(telegram_user_id, phone, full_name, consented_at)
        except IntegrityError:
            # Lost a race on the phone or Telegram ID unique constraint; the retry sees the winner's row.
            pass
        try:
            return await self._register(telegram_user_id, phone, full_name, consented_at)
        except IntegrityError:
            # The plaintext number was taken again in between, by a record this bot does not reach: the
            # sealed copy alone, so the answer is the one a new number gets.
            return await self._register(telegram_user_id, phone, full_name, consented_at, plaintext=False)

    async def _register(
        self,
        telegram_user_id: int,
        phone: str,
        full_name: str,
        consented_at: datetime,
        *,
        plaintext: bool = True,
    ) -> RegistrationResult:
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            mine = await session.scalar(
                select(Patient).where(
                    Patient.telegram_user_id == telegram_user_id, Patient.deleted_at.is_(None)
                )
            )
            if mine is not None:
                return RegistrationResult(RegistrationOutcome.ALREADY_REGISTERED, _view(mine, phone))
            # Before the number is looked up: without a key service, a tenant of several record groups
            # registers nobody, so the answer says nothing of another group's record (raises PhoneNotStored).
            await PhoneIndex.refuse_unsealed(session, keys)
            owner = await session.scalar(
                select(Patient)
                .where(PhoneIndex.matches(keys, phone, BOT_GROUPS), Patient.deleted_at.is_(None))
                .order_by(Patient.phone.is_(None), Patient.id)
                .with_for_update(key_share=True)
            )
            if owner is not None and _phone_check(owner, telegram_user_id) is PhoneCheck.LINKED_ELSEWHERE:
                await TicketService.open_or_get(session, patient_id=owner.id, reason="registration_conflict")
                _audit(session, owner.id, RegistrationOutcome.LINKED_ELSEWHERE)
                return RegistrationResult(RegistrationOutcome.LINKED_ELSEWHERE, None)
            if owner is not None:  # walk-in record created by staff with the same phone (IMP-14)
                # A record found by its sealed copy alone gets the plaintext back while Phase 1 reads it,
                # unless a record of another group holds it: that one is never touched nor revealed.
                if owner.phone is None and plaintext and await PhoneIndex.plaintext_free(session, phone):
                    owner.phone = phone
                owner.telegram_user_id = telegram_user_id
                owner.full_name = full_name
                owner.consent_at = consented_at
                owner.consent_source = "telegram"
                patient, outcome = owner, RegistrationOutcome.LINKED_WALK_IN
            else:
                # A number held in plain text by another record group: this record keeps it sealed only,
                # and the patient sees what a new number gets (no hint that another branch has it).
                free = plaintext and await PhoneIndex.plaintext_free(session, phone)
                patient = Patient(
                    id=uuid.uuid7(),
                    telegram_user_id=telegram_user_id,
                    phone=phone if free else None,
                    full_name=full_name,
                    consent_at=consented_at,
                    consent_source="telegram",
                    registered_via="bot",
                )
                session.add(patient)
                outcome = RegistrationOutcome.REGISTERED
            # Dual write (data LLD 4.4): found by the desk's search. Raises PhoneNotStored, before anything is
            # written, when the number could be kept neither in plain text nor sealed.
            PhoneIndex.kept(keys, patient, phone)
            await session.flush()
            _audit(session, patient.id, outcome)
            return RegistrationResult(outcome, _view(patient, phone))

    async def flag_phone_conflict(self, phone: str) -> None:
        """E1-S2-AC4: the sender's own number belongs to another Telegram account; ask staff to follow up."""
        keys = await self._phones.keys()
        async with tenant_session(self._session_factory) as session:
            owner = await session.scalar(
                select(Patient)
                .where(PhoneIndex.matches(keys, phone, BOT_GROUPS), Patient.deleted_at.is_(None))
                .order_by(Patient.phone.is_(None), Patient.id)  # the Phase 1 record first
            )
            if owner is None:
                return
            await TicketService.open_or_get(session, patient_id=owner.id, reason="registration_conflict")
            AuditService.record(
                session,
                actor_type="patient_button",
                actor_id=None,
                action="patient.phone_conflict",
                args={},
                result="LINKED_ELSEWHERE",
                patient_id=owner.id,
                latency_ms=None,
            )

    async def delete_patient(self, patient_id: UUID, *, now: datetime) -> int:
        """E1-S4-AC2: cancel upcoming appointments, anonymise, set deleted_at. Returns the cancelled count."""
        async with tenant_session(self._session_factory) as session:
            patient = await session.scalar(
                select(Patient)
                .where(Patient.id == patient_id, Patient.deleted_at.is_(None))
                .with_for_update(key_share=True)
            )
            if patient is None:
                return 0
            upcoming = (
                await session.scalars(
                    select(Appointment)
                    .where(
                        Appointment.patient_id == patient_id,
                        Appointment.status == "booked",
                        Appointment.start_time > now,
                    )
                    .with_for_update()
                )
            ).all()
            for appointment in upcoming:
                appointment.status = "cancelled"
                appointment.cancelled_at = now
                appointment.cancelled_by_kind = "patient"
                appointment.cancel_reason = "Patient deleted their data"
                await end_open_intents(session, appointment.id, actor="patient")  # E19
            # GAP-25: Telegram ID cleared too, so the sender is treated as a new user (E1-S4-AC3).
            patient.full_name = "Deleted patient"
            patient.phone = None
            patient.telegram_user_id = None
            patient.phone_ct = patient.phone_bidx = patient.phone_last4 = None
            patient.deleted_at = now
            await _erase_own_account_holder(session, patient_id, now)
            AuditService.record(
                session,
                actor_type="patient_button",
                actor_id=None,
                action="patient.delete",
                args={"cancelled_appointments": len(upcoming)},
                result="OK",
                patient_id=patient_id,
                latency_ms=None,
            )
            return len(upcoming)
