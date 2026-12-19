"""E7-S1-AC3: the seed creates doctors, weekly schedules, FAQ entries and synthetic patients."""

import asyncio
import os
import sys
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import (
    Appointment,
    ClinicInfo,
    ClinicSettings,
    Doctor,
    DoctorSchedule,
    Organisation,
    Patient,
)
from clinic.org.infra.models import DoctorBranch
from clinic.shared.tenancy import TENANT_1_ID, TENANT_1_MAIN_BRANCH_ID
from seed import run_seed

from .conftest import BACKEND_DIR

Factory = async_sessionmaker[AsyncSession]
TODAY = date(2030, 1, 9)  # a Wednesday, far from real data


async def _count(session: AsyncSession, model: type) -> int:
    return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_seed_creates_the_demo_clinic(settings: Settings, session_factory: Factory) -> None:
    await run_seed(session_factory, clinic_timezone=settings.clinic_timezone, today=TODAY)
    async with session_factory() as session:
        assert await _count(session, ClinicSettings) == 1
        doctors = (await session.scalars(select(Doctor))).all()
        assert len(doctors) == 3
        assert all(doctor.active for doctor in doctors)
        schedules = (await session.scalars(select(DoctorSchedule))).all()
        assert {s.doctor_id for s in schedules} == {d.id for d in doctors}
        assert {s.branch_id for s in schedules} == {TENANT_1_MAIN_BRANCH_ID}
        assert await _count(session, DoctorBranch) == len(doctors)
        rows_per_day = Counter((s.doctor_id, s.weekday) for s in schedules)
        assert max(rows_per_day.values()) >= 2, "lunch breaks are modelled as two rows per weekday"
        topics = set((await session.scalars(select(ClinicInfo.topic))).all())
        assert topics == {"timings", "fees", "address", "parking", "what_to_bring"}
        patients = (await session.scalars(select(Patient))).all()
        assert len(patients) == 8
        assert all(p.telegram_user_id is None for p in patients), "synthetic patients must be unreachable"
        assert all(p.phone and p.phone.startswith("+120255501") for p in patients)
        settings_row = await session.get_one(ClinicSettings, 1)
        assert settings_row.timezone == settings.clinic_timezone
        assert settings_row.emergency_number == "112"
        assert "chest pain" in settings_row.emergency_phrases


async def run_script(**env: str) -> tuple[int | None, str]:
    """`scripts/seed.py --target test` in a process of its own: exit status and stderr."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "scripts/seed.py", "--target", "test", cwd=BACKEND_DIR, env={**os.environ, **env},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, stderr = await process.communicate()
    return process.returncode, stderr.decode()


async def test_seed_script_onboards_tenant_1_on_an_empty_database(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    """Revision 0006's root keys: with no organisations row the seed creates tenant 1's first, named like
    revision 0004 names it. The app role cannot (revision 0007), so this runs the script itself, which picks
    the role for each part; a second run changes nothing."""
    async with migrator_engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        # The main branch `clean_db` made goes too: the seed makes it again.
        await conn.execute(text(f'DELETE FROM "{settings.db_test_schema}".branches'))  # noqa: S608
        await conn.execute(text(f'DELETE FROM "{settings.db_test_schema}".organisations'))  # noqa: S608
    for _ in range(2):
        status, stderr = await run_script()
        assert status == 0, stderr
    async with session_factory() as session:
        organisation = await session.get_one(Organisation, TENANT_1_ID)
        assert (organisation.legal_name, organisation.display_name, organisation.kind) == (
            "Demo Family Clinic",
            "Demo Family Clinic",
            "clinic",
        )
        assert await _count(session, Doctor) == 3


async def test_seed_appointments_cover_two_weeks_and_respect_rules(
    settings: Settings, session_factory: Factory
) -> None:
    await run_seed(session_factory, clinic_timezone=settings.clinic_timezone, today=TODAY)
    tz = ZoneInfo(settings.clinic_timezone)
    async with session_factory() as session:
        appointments = (await session.scalars(select(Appointment))).all()
        schedules = (await session.scalars(select(DoctorSchedule))).all()
    assert appointments
    start_of_today = datetime.combine(TODAY, datetime.min.time(), tzinfo=tz)
    for appt in appointments:
        local = appt.start_time.astimezone(tz)
        assert TODAY - timedelta(days=7) <= local.date() <= TODAY + timedelta(days=7)
        if appt.status == "booked":
            assert appt.start_time > start_of_today
        else:
            assert appt.status in {"completed", "no_show"}
            assert appt.end_time <= start_of_today
        matching = [
            s
            for s in schedules
            if s.doctor_id == appt.doctor_id
            and s.weekday == local.weekday()
            and s.start_time <= local.time()
            and (local + timedelta(minutes=s.slot_minutes)).time() <= s.end_time
        ]
        assert matching, f"{appt.ref} is outside the doctor's schedule"
        assert appt.end_time - appt.start_time == timedelta(minutes=matching[0].slot_minutes)
    booked = [a for a in appointments if a.status == "booked"]
    assert max(Counter(a.patient_id for a in booked).values()) <= 3
    per_doctor_day = Counter((a.patient_id, a.doctor_id, a.start_time.astimezone(tz).date()) for a in booked)
    assert max(per_doctor_day.values()) == 1
    assert {a.status for a in appointments} >= {"booked", "completed", "no_show"}


async def test_seed_is_idempotent(settings: Settings, session_factory: Factory) -> None:
    await run_seed(session_factory, clinic_timezone=settings.clinic_timezone, today=TODAY)
    async with session_factory() as session:
        first = [await _count(session, m) for m in (Doctor, DoctorSchedule, ClinicInfo, Patient, Appointment)]
    await run_seed(session_factory, clinic_timezone=settings.clinic_timezone, today=TODAY)
    async with session_factory() as session:
        second = [
            await _count(session, m) for m in (Doctor, DoctorSchedule, ClinicInfo, Patient, Appointment)
        ]
    assert first == second


async def test_seed_refuses_to_run_in_production(session_factory: Factory) -> None:
    status, stderr = await run_script(ENV="production")
    assert status != 0
    assert "production" in stderr
    async with session_factory() as session:
        assert await _count(session, Doctor) == 0


async def test_seed_without_the_maintenance_password_names_it_and_writes_nothing(
    session_factory: Factory,
) -> None:
    status, stderr = await run_script(DB_TEST_MAINTENANCE_PASSWORD="")
    assert status == 2
    assert "DB_TEST_MAINTENANCE_PASSWORD is not set" in stderr
    async with session_factory() as session:
        assert await _count(session, ClinicSettings) == 0


def test_today_constant_is_a_wednesday() -> None:
    assert TODAY.weekday() == 2
    assert datetime(2030, 1, 9, tzinfo=UTC).date() == TODAY
