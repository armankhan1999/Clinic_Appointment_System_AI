"""Booking in the patient app (E06-S03-T04, AC3, AC5; backend LLD 7.4 GET /availability and
POST /appointments): a published doctor's free times without sign-in, and a booking bound to a person of the
signed-in holder's family, on the real database."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import Doctor, StaffUser
from clinic.org.infra.models import BranchDepartment, Department, DoctorBranch, DoctorDepartment

from .api_harness import add_staff
from .factories import fictional_phone
from .family_harness import Clinic, open_clinic, outside
from .scheduling.chain import _branch, _session

AVAILABILITY = "/api/patient/v1/availability"
APPOINTMENTS = "/api/patient/v1/appointments"


@pytest.fixture
async def clinic(
    settings: Settings,
    platform_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    clean_platform: None,
) -> AsyncIterator[Clinic]:
    async with open_clinic(settings, platform_engine, migrator_engine, session_factory) as opened:
        yield opened


async def add_doctors(session_factory: async_sessionmaker[AsyncSession]) -> uuid.UUID:
    """Dr Rao, published, at an open branch and at one whose patient channels are paused, every day; and a
    doctor whose profile is still a draft. Answers the open branch."""
    await add_staff(session_factory, "publisher", "admin")
    open_branch = _branch("whitefield", "Whitefield", "12.969800", "77.750000")
    paused = _branch("hebbal", "Hebbal", "13.035800", "77.597000")
    paused.patient_channels_paused = True
    ortho = Department(id=uuid.uuid7(), code="ortho", name="Orthopaedics", specialty_code="orthopaedics")
    rao = Doctor(
        id=uuid.uuid7(),
        name="Dr. Kavya Rao",
        specialty="Orthopaedics",
        slug="dr-kavya-rao",
        profile_status="published",
        profile_published_at=datetime.now(UTC),
    )
    draft = Doctor(
        id=uuid.uuid7(), name="Dr. Draft Profile", specialty="Orthopaedics", slug="dr-draft-profile"
    )
    async with session_factory() as session:
        rao.profile_published_by = await session.scalar(
            select(StaffUser.id).where(StaffUser.username == "publisher")
        )
        session.add_all([open_branch, paused, ortho, rao, draft])
        await session.flush()
        session.add_all(
            [
                *(BranchDepartment(branch_id=b.id, department_id=ortho.id) for b in (open_branch, paused)),
                *(
                    DoctorBranch(doctor_id=d.id, branch_id=b.id)
                    for d in (rao, draft)
                    for b in (open_branch, paused)
                ),
                *(
                    DoctorDepartment(doctor_id=d.id, department_id=ortho.id, is_primary=True)
                    for d in (rao, draft)
                ),
            ]
        )
        await session.flush()  # the schedules' key is (doctor, branch), which the unit of work cannot see
        session.add_all(
            [
                *(_session(d.id, open_branch.id, ortho.id, day, 9) for d in (rao, draft) for day in range(7)),
                *(_session(rao.id, paused.id, ortho.id, day, 14) for day in range(7)),
            ]
        )
        await session.commit()
    return open_branch.id


async def test_a_caregiver_books_a_published_doctor_for_their_child_and_for_nobody_elses(
    clinic: Clinic, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    whitefield = await add_doctors(session_factory)
    adult, guardian = clinic.notices["consent_text"], clinic.notices["guardian_consent"]
    csrf = await clinic.sign_in(fictional_phone())
    asha = await clinic.add(
        csrf, full_name="Asha Verma", date_of_birth="1985-02-14", sex="female", relationship="self",
        notice_version_id=adult,
    )  # fmt: skip
    rohan = await clinic.add(
        csrf, full_name="Rohan Verma", date_of_birth="2015-07-03", sex="male", relationship="child",
        notice_version_id=guardian,
    )  # fmt: skip
    assert (asha.status_code, rohan.status_code) == (201, 201), rohan.text
    rohan_id = rohan.json()["person_id"]

    times = await outside(clinic.phone.get(AVAILABILITY, params={"doctor": "dr-kavya-rao"}))
    hidden = await outside(clinic.phone.get(AVAILABILITY, params={"doctor": "dr-draft-profile"}))
    assert times.status_code == 200, times.text
    assert times.json()["doctor_name"] == "Dr. Kavya Rao"
    slots = times.json()["slots"]
    assert slots, "a session every day leaves free times in the booking window"
    assert {slot["branch_name"] for slot in slots} == {"Whitefield"}, "a paused branch offers nothing"
    assert (hidden.status_code, hidden.json()["code"]) == (404, "NOT_FOUND"), "only published doctors"

    first = slots[0]
    body = {
        "person_id": rohan_id,
        "doctor": "dr-kavya-rao",
        "branch_id": first["branch_id"],
        "start": first["start"],
    }
    key = {"Idempotency-Key": "patient-booking-0001"}
    booked = await outside(clinic.phone.post(APPOINTMENTS, json=body, headers={**csrf, **key}))
    again = await outside(clinic.phone.post(APPOINTMENTS, json=body, headers={**csrf, **key}))
    taken = await outside(
        clinic.phone.post(
            APPOINTMENTS,
            json={**body, "person_id": asha.json()["person_id"]},
            headers={**csrf, "Idempotency-Key": "patient-booking-0002"},
        )
    )

    assert booked.status_code == 201, booked.text
    answer = booked.json()
    assert (answer["person_name"], answer["relationship"], answer["date_of_birth"]) == (
        "Rohan Verma",
        "child",
        "2015-07-03",
    ), "AC3: the confirmation names the person the booking is for"
    assert (answer["doctor_name"], answer["status"], answer["slot"]["start"]) == (
        "Dr. Kavya Rao",
        "booked",
        first["start"],
    )
    assert again.status_code == 201
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert again.json()["appointment_id"] == answer["appointment_id"], "a retry books nothing twice"
    assert (taken.status_code, taken.json()["code"]) == (409, "SLOT_TAKEN")
    assert taken.json()["alternatives"], "the next free times of the same doctor"

    stranger = await clinic.sign_in(fictional_phone())
    foreign = await outside(
        clinic.phone.post(
            APPOINTMENTS,
            json={**body, "start": slots[1]["start"]},
            headers={**stranger, "Idempotency-Key": "patient-booking-0003"},
        )
    )
    assert (foreign.status_code, foreign.json()["code"]) == (404, "NOT_FOUND"), "AC5"

    [row] = await clinic.rows(
        "select a.patient_id, a.branch_id, a.booking_channel, a.source, l.account_holder_id = "
        "a.booked_by_account_holder_id as by_holder from appointments a join family_links l "
        "on l.patient_id = a.patient_id"
    )
    assert (str(row.patient_id), row.branch_id, row.booking_channel, row.source, row.by_holder) == (
        rohan_id,
        whitefield,
        "web",
        "web",
        True,
    )
    idor = await clinic.rows("select entity_id, result from audit_log where action = 'security.idor_attempt'")
    assert [(r.entity_id, r.result) for r in idor] == [(rohan_id, "DENIED")]
