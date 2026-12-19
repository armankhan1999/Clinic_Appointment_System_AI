"""Synthetic rows for integration tests. Phones use the NANPA fictional range 555-0100 to 555-0199."""

import uuid
from datetime import UTC, datetime, time, timedelta
from itertools import count
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from clinic.db.models import Appointment, Doctor, DoctorSchedule, Patient
from clinic.shared.tenancy import TENANT_1_MAIN_BRANCH_ID
from seed import CLINIC

if TYPE_CHECKING:
    from clinic.agent.tools import AgentServices

_phone_suffix = count()
# The seed and the tests' fixed numbers use area code 202; the factory's own numbers never meet them.
FACTORY_AREA_CODE = "312"
EMERGENCY_PHRASES: tuple[str, ...] = tuple(CLINIC["emergency_phrases"])


def fictional_phone() -> str:
    return f"+1{FACTORY_AREA_CODE}555{next(_phone_suffix) % 100 + 100:04d}"


async def add_main_branch(conn: AsyncConnection, schema: str, branch_id: uuid.UUID) -> None:
    """The first branch of the tenant in context, as revision 0011 makes tenant 1's."""
    await conn.execute(
        text(
            f'INSERT INTO "{schema}".branches '  # noqa: S608  # schema from the test settings
            "(id, code, name, kind, address, city, state_code, pincode, phone, status) VALUES (:id, 'main', "
            "'Main', 'clinic', '12 Example Road', 'Bengaluru', 'KA', '560001', '+12025550100', 'active')"
        ),
        {"id": branch_id},
    )


async def make_doctor(
    session: AsyncSession,
    *,
    name: str = "Dr. Test",
    specialty: str = "General Physician",
    active: bool = True,
) -> Doctor:
    doctor = Doctor(name=name, specialty=specialty, active=active)
    session.add(doctor)
    await session.flush()
    return doctor


async def add_schedule(
    session: AsyncSession, doctor: Doctor, weekday: int, start: time, end: time, slot_minutes: int = 15
) -> DoctorSchedule:
    row = DoctorSchedule(
        doctor_id=doctor.id, weekday=weekday, start_time=start, end_time=end, slot_minutes=slot_minutes
    )
    session.add(row)
    await session.flush()
    return row


async def make_patient(
    session: AsyncSession,
    *,
    phone: str | None = None,
    telegram_user_id: int | None = None,
    name: str = "Asha Rao",
) -> Patient:
    patient = Patient(
        phone=phone or fictional_phone(),
        full_name=name,
        telegram_user_id=telegram_user_id,
        consent_at=datetime.now(UTC),
        consent_source="telegram" if telegram_user_id else "staff_verbal",
        registered_via="bot" if telegram_user_id else "staff",
    )
    session.add(patient)
    await session.flush()
    return patient


def future_slot(hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2030, 1, 7, hour, minute, tzinfo=UTC)


async def make_appointment(
    session: AsyncSession,
    *,
    doctor: Doctor,
    patient: Patient,
    start: datetime,
    minutes: int = 15,
    status: str = "booked",
) -> Appointment:
    """`ref` is left to the column default, as the previous release leaves it until contract revision 0029."""
    appointment = Appointment(
        doctor_id=doctor.id,
        patient_id=patient.id,
        branch_id=TENANT_1_MAIN_BRANCH_ID,
        start_time=start,
        end_time=start + timedelta(minutes=minutes),
        status=status,
        source="bot",
        cancelled_at=datetime.now(UTC) if status == "cancelled" else None,
        cancelled_by_kind="patient" if status == "cancelled" else None,
    )
    session.add(appointment)
    await session.flush()
    return appointment


async def make_clinic_settings(session: AsyncSession) -> None:
    from clinic.db.models import ClinicSettings

    session.add(
        ClinicSettings(
            id=1,
            clinic_name="Demo Family Clinic",
            phone="+12025550100",
            address="12 Example Road",
            staff_hours_text="Monday to Saturday, 9:00 AM to 6:00 PM",
            timezone="Asia/Kolkata",
            emergency_number="112",
            # Same list as scripts/seed.py, so tests exercise the configured phrases.
            emergency_phrases=list(EMERGENCY_PHRASES),
        )
    )
    await session.flush()


def agent_services(session_factory: object, clock: object | None = None) -> AgentServices:
    """All tool services over one session factory; `clock` pins "now" for availability and booking."""
    from clinic.agent.tools import AgentServices
    from clinic.services.alerts import AlertService
    from clinic.services.availability import AvailabilityService
    from clinic.services.booking import BookingService
    from clinic.services.clinic_settings import ClinicSettingsService
    from clinic.services.doctors import DoctorService
    from clinic.services.faq import FaqService
    from clinic.services.handoff import HandoffService

    factory: Any = session_factory
    settings = ClinicSettingsService(factory)
    extra: dict[str, Any] = {"clock": clock} if clock is not None else {}
    return AgentServices(
        doctors=DoctorService(factory),
        availability=AvailabilityService(factory, settings, **extra),
        booking=BookingService(factory, settings, **extra),
        alerts=AlertService(factory),
        faq=FaqService(factory),
        handoff=HandoffService(factory),
    )
