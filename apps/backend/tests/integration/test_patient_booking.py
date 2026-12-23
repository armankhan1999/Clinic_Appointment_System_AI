"""Booking in the patient app (E06-S03-T04, AC3, AC5; E03-S07-T01; backend LLD 7.4 GET /availability,
POST /slot-holds and POST /appointments): a published doctor's free times without sign-in, a hold on the
chosen time for the signed-in holder, and a booking from that hold bound to a person of the holder's family,
on the real database."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.routing import Mount

from clinic.api.patient_app import PATIENT_API_PATH
from clinic.config import Settings
from clinic.db.models import Doctor, StaffUser
from clinic.org.infra.models import BranchDepartment, Department, DoctorBranch, DoctorDepartment
from clinic.services.booking import constraint_name

from .api_harness import add_staff
from .factories import fictional_phone
from .family_harness import Clinic, open_clinic, outside
from .scheduling.chain import _branch, _session

AVAILABILITY = "/api/patient/v1/availability"
HOLDS = "/api/patient/v1/slot-holds"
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


@pytest.fixture
async def rival(clinic: Clinic) -> AsyncIterator[httpx.AsyncClient]:
    """Another holder's phone, signed in beside the caregiver's."""
    async with clinic.another_phone() as phone:
        yield phone


async def test_a_caregiver_books_a_published_doctor_for_their_child_and_for_nobody_elses(
    clinic: Clinic, rival: httpx.AsyncClient, session_factory: async_sessionmaker[AsyncSession]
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
    chosen = {"doctor": "dr-kavya-rao", "branch_id": first["branch_id"], "start": first["start"]}
    held = await outside(
        clinic.phone.post(HOLDS, json=chosen, headers={**csrf, "Idempotency-Key": "patient-hold-0001"})
    )
    assert held.status_code == 201, held.text
    hold = held.json()
    left = datetime.fromisoformat(hold["expires_at"]) - datetime.fromisoformat(hold["server_time"])
    assert left.total_seconds() == 300, "a 5-minute countdown in server time"
    stranger = await clinic.sign_in(fictional_phone(), rival)
    raced = await outside(
        rival.post(HOLDS, json=chosen, headers={**stranger, "Idempotency-Key": "patient-hold-0002"})
    )
    assert (raced.status_code, raced.json()["code"]) == (409, "SLOT_TAKEN"), "one holder at a time"
    assert raced.json()["alternatives"], "the next free times of the same doctor"
    while_held = await outside(clinic.phone.get(AVAILABILITY, params={"doctor": "dr-kavya-rao"}))
    assert first["start"] not in {s["start"] for s in while_held.json()["slots"]}, "search sees it taken"

    body = {**chosen, "person_id": rohan_id, "hold_id": hold["hold_id"]}
    key = {"Idempotency-Key": "patient-booking-0001"}
    booked = await outside(clinic.phone.post(APPOINTMENTS, json=body, headers={**csrf, **key}))
    again = await outside(clinic.phone.post(APPOINTMENTS, json=body, headers={**csrf, **key}))
    spent = await outside(
        clinic.phone.post(
            APPOINTMENTS,
            json={**body, "person_id": asha.json()["person_id"]},
            headers={**csrf, "Idempotency-Key": "patient-booking-0002"},
        )
    )
    taken = await outside(
        clinic.phone.post(HOLDS, json=chosen, headers={**csrf, "Idempotency-Key": "patient-hold-0003"})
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
    assert (spent.status_code, spent.json()["code"]) == (409, "HOLD_EXPIRED"), "a hold books once"
    assert (taken.status_code, taken.json()["code"]) == (409, "SLOT_TAKEN"), "a booked time is not held"

    foreign = await outside(
        rival.post(
            APPOINTMENTS,
            json={**body, "start": slots[1]["start"]},
            headers={**stranger, "Idempotency-Key": "patient-booking-0003"},
        )
    )
    assert (foreign.status_code, foreign.json()["code"]) == (404, "NOT_FOUND"), "AC5"

    second = {**chosen, "start": slots[1]["start"]}
    theirs = await outside(
        rival.post(HOLDS, json=second, headers={**stranger, "Idempotency-Key": "patient-hold-0004"})
    )
    assert theirs.status_code == 201, theirs.text
    not_mine = await outside(
        clinic.phone.post(
            APPOINTMENTS,
            json={**second, "person_id": asha.json()["person_id"], "hold_id": theirs.json()["hold_id"]},
            headers={**csrf, "Idempotency-Key": "patient-booking-0004"},
        )
    )
    assert (not_mine.status_code, not_mine.json()["code"]) == (404, "NOT_FOUND"), "a hold is its holder's"
    released = await outside(rival.delete(f"{HOLDS}/{theirs.json()['hold_id']}", headers=stranger))
    assert released.status_code == 204, released.text
    mine = await outside(
        clinic.phone.post(HOLDS, json=second, headers={**csrf, "Idempotency-Key": "patient-hold-0005"})
    )
    assert mine.status_code == 201, "a released time can be held again"
    await clinic.rows(
        "update slot_holds set expires_at = now() - interval '1 second' where id = :id returning id",
        id=uuid.UUID(mine.json()["hold_id"]),
    )
    lapsed = await outside(
        clinic.phone.post(
            APPOINTMENTS,
            json={**second, "person_id": asha.json()["person_id"], "hold_id": mine.json()["hold_id"]},
            headers={**csrf, "Idempotency-Key": "patient-booking-0005"},
        )
    )
    assert (lapsed.status_code, lapsed.json()["code"]) == (409, "HOLD_EXPIRED")
    after_lapse = await outside(
        rival.post(HOLDS, json=second, headers={**stranger, "Idempotency-Key": "patient-hold-0006"})
    )
    assert after_lapse.status_code == 201, "a lapsed hold blocks nobody"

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


async def test_one_holder_keeps_one_time_even_when_their_holds_race(
    clinic: Clinic, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Security review: four holds by one holder at once leave one active hold, so a holder cannot block a
    doctor's calendar; the database refuses a second active hold of one holder outright."""
    await add_doctors(session_factory)
    csrf = await clinic.sign_in(fictional_phone())
    times = await outside(clinic.phone.get(AVAILABILITY, params={"doctor": "dr-kavya-rao"}))
    first, second = times.json()["slots"][:2]

    async def hold(slot: dict[str, str], n: int) -> httpx.Response:
        chosen = {"doctor": "dr-kavya-rao", "branch_id": slot["branch_id"], "start": slot["start"]}
        headers = {**csrf, "Idempotency-Key": f"race-hold-{n:04d}"}
        return await outside(clinic.phone.post(HOLDS, json=chosen, headers=headers))

    answers = await asyncio.gather(*(hold(slot, n) for n, slot in enumerate((first, second, first, second))))

    assert {a.status_code for a in answers} <= {201, 409}, [a.text for a in answers]
    assert {a.json()["code"] for a in answers if a.status_code == 409} <= {"CONFLICT", "SLOT_TAKEN"}
    [active] = await clinic.rows(
        "select count(*) as n from slot_holds where kind = 'booking' and status = 'active'"
    )
    assert active.n == 1
    with pytest.raises(IntegrityError) as refused:
        await clinic.rows(
            "insert into slot_holds (branch_id, doctor_id, start_time, end_time, kind, expires_at, "
            "idempotency_key, created_by) select branch_id, doctor_id, start_time + interval '1 hour', "
            "end_time + interval '1 hour', kind, expires_at, 'second-hold', created_by from slot_holds "
            "where kind = 'booking' and status = 'active' returning id"
        )
    assert constraint_name(refused.value) == "ux_slot_holds_booking_holder"


async def test_a_removal_between_the_pickers_check_and_the_insert_stops_the_booking(
    clinic: Clinic, session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Security review (E06-S08): the booking checks the family link again, share-locked, in its own
    transaction, so a removal that commits after the picker's check books nothing."""
    await add_doctors(session_factory)
    csrf = await clinic.sign_in(fictional_phone())
    added = await clinic.add(
        csrf, full_name="Asha Verma", date_of_birth="1985-02-14", sex="female", relationship="self",
        notice_version_id=clinic.notices["consent_text"],
    )  # fmt: skip
    assert added.status_code == 201, added.text
    asha = added.json()["person_id"]
    times = await outside(clinic.phone.get(AVAILABILITY, params={"doctor": "dr-kavya-rao"}))
    first = times.json()["slots"][0]
    chosen = {"doctor": "dr-kavya-rao", "branch_id": first["branch_id"], "start": first["start"]}
    held = await outside(
        clinic.phone.post(HOLDS, json=chosen, headers={**csrf, "Idempotency-Key": "toctou-hold-0001"})
    )
    assert held.status_code == 201, held.text

    mounted = next(r.app for r in clinic.app.routes if isinstance(r, Mount) and r.path == PATIENT_API_PATH)
    assert isinstance(mounted, FastAPI)
    directory = mounted.state.directory
    looked_up = directory.published_doctor

    async def removed_meanwhile(slug: str) -> tuple[uuid.UUID, str]:
        found: tuple[uuid.UUID, str] = await looked_up(slug)
        await clinic.rows(  # the desk ends the link after the picker's check, before the booking's insert
            "update family_links set status = 'revoked', revoked_at = now() "
            "where patient_id = :p returning id",
            p=asha,
        )
        return found

    monkeypatch.setattr(directory, "published_doctor", removed_meanwhile)
    booked = await outside(
        clinic.phone.post(
            APPOINTMENTS,
            json={**chosen, "person_id": asha, "hold_id": held.json()["hold_id"]},
            headers={**csrf, "Idempotency-Key": "toctou-booking-0001"},
        )
    )
    assert (booked.status_code, booked.json()["code"]) == (404, "NOT_FOUND"), booked.text
    assert not await clinic.rows("select 1 from appointments where patient_id = :p", p=asha)
    idor = await clinic.rows(
        "select entity_id, args_json ->> 'operation' as operation from audit_log "
        "where action = 'security.idor_attempt'"
    )
    assert [tuple(r) for r in idor] == [(asha, "book")]
