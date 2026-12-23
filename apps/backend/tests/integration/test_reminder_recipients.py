"""Who gets a family member's reminder (E06-S05-AC1 to AC3), through the reminder job: the account holder,
told whose visit it is, and never the dependant; a holder who is not on Telegram is left to the channel
reminders of E14, so nothing is claimed for them here."""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Patient, Reminder
from clinic.patients.infra.models import AccountHolder, FamilyLink
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.services.reminders import ReminderService

from .factories import make_appointment, make_clinic_settings, make_doctor
from .test_reminders import FakeSender

Factory = async_sessionmaker[AsyncSession]
START = datetime(2030, 1, 9, 10, 30, tzinfo=ZoneInfo("Asia/Kolkata"))


async def _family(
    session: AsyncSession, telegram: int | None, *, own_reminders: bool = True
) -> list[Patient]:
    """A holder with their own person and a child; `own_reminders` false: the holder's link to the child
    receives none (a claimed adult who did not allow the caregiver)."""
    holder = AccountHolder(id=uuid.uuid7(), telegram_user_id=telegram, preferred_channel="telegram")
    if telegram is None:
        holder.phone_ct, holder.phone_bidx, holder.phone_last4 = b"x" * 40, b"i" * 32, "0101"
        holder.enc_key_version = holder.bidx_key_version = 1
    session.add(holder)
    people = [
        Patient(id=uuid.uuid7(), full_name=name, consent_at=START, consent_source="web", registered_via="web")
        for name in ("Asha Verma", "Rohan Verma")
    ]
    session.add_all(people)
    await session.flush()
    for person, relationship in zip(people, ("self", "child"), strict=True):
        session.add(
            FamilyLink(
                id=uuid.uuid7(), account_holder_id=holder.id, patient_id=person.id, relationship=relationship,
                receives_reminders=own_reminders or relationship == "self",
            )
        )  # fmt: skip
    await session.flush()
    return people


async def test_a_dependants_reminder_goes_to_the_holder_and_names_the_person(
    session_factory: Factory,
) -> None:
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor = await make_doctor(session, name="Dr. Rao")
        _, child = await _family(session, 5_001)
        _, quiet_child = await _family(session, 5_002, own_reminders=False)
        _, whatsapp_child = await _family(session, None)
        for minutes, person in enumerate((child, quiet_child, whatsapp_child)):
            start = START + timedelta(minutes=15 * minutes)
            appointment = await make_appointment(session, doctor=doctor, patient=person, start=start)
            appointment.created_at = START - timedelta(days=3)
        await session.commit()
    sender = FakeSender()
    service = ReminderService(
        session_factory, ClinicSettingsService(session_factory), sender,
        clock=lambda: START - timedelta(hours=23), retry_delays=(0, 0, 0),
    )  # fmt: skip

    report = await service.run_once()

    # AC1: the holder, with the person's name; AC3: name, doctor, branch, date and time, nothing clinical.
    [(chat_id, reply)] = sender.sent
    assert chat_id == 5_001
    assert reply.text.startswith("Reminder: Rohan Verma's appointment")
    assert "Dr. Rao" in reply.text
    assert "Wednesday, 9 January 2030 at 10:30 AM" in reply.text
    # The buttons would act on the holder's own record: a family member's visit is managed in the app.
    assert not reply.inline_buttons
    assert report.sent == 1
    async with session_factory() as session:
        claimed = (await session.scalars(select(Reminder.appointment_id))).all()
    # AC2: a link without reminders gets none; a holder who is only on WhatsApp is left for E14 unclaimed.
    assert len(claimed) == 1
