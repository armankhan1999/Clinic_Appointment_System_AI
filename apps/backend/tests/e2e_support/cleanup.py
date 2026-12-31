"""Deletes rows the E2E specs created, and only those: every row must carry the E2E marker.

    uv run python -m tests.e2e_support.cleanup --patient <uuid> --doctor <uuid> --staff e2e_tmp_name

A patient goes with its appointments (and their reminders and notifications), handoff tickets and
emergency alerts; a doctor with its weekly hours, leave days and breaks (refused while it has appointments or
OPD tokens); a staff account with its sessions. The audit log is append-only and keeps its rows. Ids that no
longer exist are reported under "missing", so clean-up can run twice.

A patient with OPD tokens is retired instead: a token's history (queue_events) is append-only and a token's
label counts the branch's tokens of the day, so the tokens stay, cancelled, and the patient is deleted the
way the app deletes one (deleted_at set, phone and Telegram cleared), which frees the fictional number.
Walk-in tokens only: a token of a booked visit is refused.
Prints {"deleted": {...}, "retired": [...], "missing": [...]}.
"""

import argparse
import sys
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import (
    Appointment,
    Doctor,
    DoctorLeave,
    DoctorSchedule,
    EmergencyAlert,
    HandoffTicket,
    Notification,
    Patient,
    Reminder,
    StaffUser,
)
from clinic.identity.infra.models import Membership
from clinic.patients.infra.models import FamilyLink
from clinic.scheduling.infra.models import DoctorDelay, QueueToken
from clinic.shared.db import tenant_session
from tests.e2e_support.common import MARKER, STAFF_MARKER, Fixture, FixtureError, run


def is_e2e_patient(patient: Patient) -> bool:
    return (
        (patient.full_name or "").startswith(MARKER)
        and patient.registered_via == "staff"
        and patient.telegram_user_id is None
    )


# Statuses of a token still in a queue; clean-up cancels them (ck_queue_tokens_status).
_OPEN_TOKEN = ("waiting", "called", "in_consultation", "skipped")


async def _delete_patient(session: AsyncSession, patient_id: UUID) -> str | None:
    """Deleted, retired (the patient has OPD tokens), or None when the patient is gone already."""
    patient = await session.get(Patient, patient_id, with_for_update=True)
    if patient is None or patient.deleted_at is not None:
        return None
    if not is_e2e_patient(patient):
        raise FixtureError(f"patient {patient_id} is not an E2E patient")
    tokens = QueueToken.patient_id == patient_id
    has_tokens = bool(await session.scalar(select(func.count()).where(tokens)))
    if has_tokens and await session.scalar(
        select(func.count()).where(tokens, QueueToken.appointment_id.is_not(None))
    ):
        raise FixtureError(f"patient {patient_id} has a token of a booked visit; only walk-ins are handled")
    appointments = select(Appointment.id).where(Appointment.patient_id == patient_id)
    await session.execute(delete(Reminder).where(Reminder.appointment_id.in_(appointments)))
    await session.execute(delete(Notification).where(Notification.patient_id == patient_id))
    await session.execute(delete(Appointment).where(Appointment.patient_id == patient_id))
    await session.execute(delete(HandoffTicket).where(HandoffTicket.patient_id == patient_id))
    await session.execute(delete(EmergencyAlert).where(EmergencyAlert.patient_id == patient_id))
    if not has_tokens:
        # The patient's own links (a synthetic patient checked above), in the same transaction as the patient.
        await session.execute(delete(FamilyLink).where(FamilyLink.patient_id == patient_id))
        await session.execute(delete(Patient).where(Patient.id == patient_id))
        return "deleted"
    await session.execute(
        update(QueueToken)
        .where(tokens, QueueToken.status.in_(_OPEN_TOKEN))
        .values(status="cancelled", version=QueueToken.version + 1)
    )
    # Deleted as the app deletes a patient: ck_patients_deleted_anonymised wants no phone or Telegram.
    patient.deleted_at = datetime.now(UTC)
    patient.phone = patient.phone_ct = patient.phone_bidx = patient.phone_last4 = None
    patient.enc_key_version = patient.bidx_key_version = None
    await session.flush()
    return "retired"


async def _delete_doctor(session: AsyncSession, doctor_id: UUID) -> bool:
    doctor = await session.get(Doctor, doctor_id, with_for_update=True)
    if doctor is None:
        return False
    if not doctor.name.startswith(MARKER):
        raise FixtureError(f"doctor {doctor_id} is not an E2E doctor")
    if await session.scalar(select(func.count()).where(Appointment.doctor_id == doctor_id)):
        raise FixtureError(f"doctor {doctor_id} has appointments; delete those patients first")
    if await session.scalar(select(func.count()).where(QueueToken.doctor_id == doctor_id)):
        raise FixtureError(f"doctor {doctor_id} has OPD tokens, which stay with the queue's history")
    await session.execute(delete(DoctorDelay).where(DoctorDelay.doctor_id == doctor_id))
    await session.execute(delete(DoctorSchedule).where(DoctorSchedule.doctor_id == doctor_id))
    await session.execute(delete(DoctorLeave).where(DoctorLeave.doctor_id == doctor_id))
    await session.execute(delete(Doctor).where(Doctor.id == doctor_id))
    return True


async def _delete_staff(session: AsyncSession, username: str) -> bool:
    if not username.startswith(STAFF_MARKER):
        raise FixtureError(f"{username!r} is not an E2E staff username")
    user = await session.scalar(select(StaffUser).where(StaffUser.username == username).with_for_update())
    if user is None:
        return False
    await session.execute(delete(Membership).where(Membership.staff_user_id == user.id))  # its role grants
    await session.execute(delete(StaffUser).where(StaffUser.id == user.id))  # sessions cascade
    return True


def fixture(args: argparse.Namespace) -> Fixture:
    async def clean(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
        deleted: dict[str, list[str]] = {"patients": [], "doctors": [], "staff": []}
        retired: list[str] = []
        missing: list[str] = []
        async with tenant_session(session_factory) as session:
            for patient_id in args.patient:
                outcome = await _delete_patient(session, patient_id)
                {"deleted": deleted["patients"], "retired": retired, None: missing}[outcome].append(
                    str(patient_id)
                )
            for doctor_id in args.doctor:
                (deleted["doctors"] if await _delete_doctor(session, doctor_id) else missing).append(
                    str(doctor_id)
                )
            for username in args.staff:
                (deleted["staff"] if await _delete_staff(session, username) else missing).append(username)
        return {"deleted": deleted, "retired": retired, "missing": missing}

    return clean


def _arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--patient", type=UUID, action="append", default=[])
    parser.add_argument("--doctor", type=UUID, action="append", default=[])
    parser.add_argument("--staff", action="append", default=[])
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(run(fixture(_arguments(sys.argv[1:]))))
