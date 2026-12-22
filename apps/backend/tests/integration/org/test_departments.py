"""The department catalogue through the staff API against Postgres with row-level security on (E01-S03-AC1 to
AC6). North Hospital (tests/integration/hospitals.py) is on the Hospital plan here unless a test says
otherwise; South Hospital is another tenant.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from clinic.identity.app.staff_auth import staff_context
from clinic.shared.api.idempotency import REPLAYED_HEADER
from clinic.shared.errors import Forbidden, NotFound
from clinic.shared.origin import Origin
from clinic.shared.tenancy import tenant_scope

from ..hospitals import Hospitals, hospitals, open_hospitals
from ..test_staff_sign_in_api import World, world

__all__ = ["hospitals", "world"]

DEPARTMENTS = "/api/v1/departments"
ORIGIN = Origin("203.0.113.9", "pytest")


def one(department_id: object) -> str:
    return f"{DEPARTMENTS}/{department_id}"


async def add(hospitals: Hospitals, body: dict[str, Any], key: str | None = None) -> httpx.Response:
    headers = {"Idempotency-Key": key or f"department-{uuid.uuid4().hex}"}
    return await hospitals.world.client.post(DEPARTMENTS, json=body, headers=headers)


async def doctor(hospitals: Hospitals, specialty: str, name: str = "Dr Rao") -> uuid.UUID:
    doctor_id = uuid.uuid7()
    await hospitals.run(
        hospitals.world.north,
        "insert into doctors (id, name, specialty) values (:id, :name, :specialty)",
        id=doctor_id,
        name=name,
        specialty=specialty,
    )
    return doctor_id


@pytest.fixture
async def hospital(world: World, session_factory: async_sessionmaker[AsyncSession]) -> Hospitals:
    """North on the Hospital plan's departments feature."""
    return await open_hospitals(world, session_factory, features=["F1.departments"])


async def test_ac4_a_clinic_plan_tenant_is_refused_and_keeps_its_specialty_labels(
    hospitals: Hospitals,
) -> None:
    doctor_id = await doctor(hospitals, "Cardiology")
    listed = await hospitals.world.client.get(DEPARTMENTS)
    added = await add(hospitals, {"specialty_code": "cardiology"})
    review = await hospitals.world.client.get(f"{DEPARTMENTS}/mapping-review")
    for answer in (listed, added, review):
        assert (answer.status_code, answer.json()["code"]) == (403, "FEATURE_NOT_IN_PLAN"), answer.text
    [row] = await hospitals.run(
        hospitals.world.north, "select specialty from doctors where id = :id", id=doctor_id
    )
    assert row.specialty == "Cardiology"
    assert await hospitals.run(hospitals.world.north, "select 1 from departments") == []


async def test_ac1_the_starter_list_is_adopted_renamed_and_switched_on_per_branch(
    hospital: Hospitals,
) -> None:
    ids, client = hospital.ids, hospital.world.client
    first = await client.get(DEPARTMENTS)
    assert first.status_code == 200, first.text
    assert first.json()["items"] == []
    assert len(first.json()["starter"]) == 13

    body = {"specialty_code": "cardiology", "branch_ids": [str(ids["whitefield"])]}
    created = await add(hospital, body, key="adopt-cardiology-1")
    assert created.status_code == 201, created.text
    department = created.json()
    assert (department["code"], department["name"], department["status"]) == (
        "cardiology",
        "Cardiology",
        "active",
    )
    assert department["branch_ids"] == [str(ids["whitefield"])]
    again = await add(hospital, body, key="adopt-cardiology-1")
    assert (again.status_code, again.json()["id"], again.headers[REPLAYED_HEADER]) == (
        201,
        department["id"],
        "true",
    )

    listed = (await client.get(DEPARTMENTS)).json()
    assert "cardiology" not in {each["code"] for each in listed["starter"]}
    assert len(listed["starter"]) == 12

    switched = await hospital.patch(
        one(department["id"]),
        {"name": "Heart Care", "branch_ids": [str(ids["whitefield"]), str(ids["koramangala"])]},
        created.headers["ETag"],
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["name"] == "Heart Care"
    assert sorted(switched.json()["branch_ids"]) == sorted([str(ids["whitefield"]), str(ids["koramangala"])])
    stale = await hospital.patch(one(department["id"]), {"name": "Cardiac"}, created.headers["ETag"])
    assert (stale.status_code, stale.json()["code"]) == (412, "PRECONDITION_FAILED")

    service = hospital.departments()
    with tenant_scope(staff_context(hospital.world.north, hospital.world.staff[hospital.world.north])):
        assert await service.active_at(ids["koramangala"]) == [uuid.UUID(department["id"])]
        assert await service.active_at(ids["main"]) == []

    # AC6: audited, and announced for consoles and other processes.
    created_rows = await hospital.audit(hospital.world.north, "department.created")
    updated_rows = await hospital.audit(hospital.world.north, "department.updated")
    assert (len(created_rows), len(updated_rows)) == (1, 1)
    events = await hospital.run(
        hospital.world.north,
        "select payload from outbox_events where event_type = 'tenant.settings_changed' order by occurred_at",
    )
    assert [row.payload["section"] for row in events] == ["departments", "departments"]


async def test_ac1_a_branch_admin_switches_their_branch_but_not_the_catalogue(hospital: Hospitals) -> None:
    created = await add(hospital, {"specialty_code": "ent"})
    department_id = uuid.UUID(created.json()["id"])
    service = hospital.departments()
    principal = await hospital.principal("branch_admin", "whitefield")
    with tenant_scope(staff_context(hospital.world.north, principal.user_id)):
        switched = await service.update(
            principal, department_id, 1, {"branch_ids": [hospital.ids["whitefield"]]}, ORIGIN
        )
        assert switched.branch_ids == (hospital.ids["whitefield"],)
        with pytest.raises(Forbidden):
            await service.update(principal, department_id, 2, {"name": "Ear, Nose and Throat"}, ORIGIN)
        with pytest.raises(NotFound):
            await service.update(
                principal, department_id, 2, {"branch_ids": [hospital.ids["koramangala"]]}, ORIGIN
            )


async def test_ac2_matching_specialties_are_linked_and_the_rest_wait_for_review(hospital: Hospitals) -> None:
    # Dermatology: the sign-in fixture already gives North a Cardiology doctor, who stays unmatched here.
    [seeded] = await hospital.run(hospital.world.north, "select id, name, specialty from doctors")
    exact = await doctor(hospital, "Dermatology", "Dr Iyer")
    cased = await doctor(hospital, " dermatology ", "Dr Menon")
    unmatched = await doctor(hospital, "Sports medicine", "Dr Shah")

    created = await add(hospital, {"specialty_code": "dermatology"})
    assert created.json()["doctor_count"] == 2
    linked = await hospital.run(
        hospital.world.north, "select doctor_id, is_primary from doctor_departments order by doctor_id"
    )
    assert {(row.doctor_id, row.is_primary) for row in linked} == {(exact, True), (cased, True)}

    review = await hospital.world.client.get(f"{DEPARTMENTS}/mapping-review")
    assert review.status_code == 200, review.text
    waiting = {"doctor_id": str(seeded.id), "doctor_name": seeded.name, "specialty": seeded.specialty}
    assert review.json()["items"] == [
        waiting,
        {"doctor_id": str(unmatched), "doctor_name": "Dr Shah", "specialty": "Sports medicine"},
    ]
    [count] = await hospital.run(hospital.world.north, "select count(*) as n from departments")
    assert count.n == 1, "no department is created or guessed for an unmatched specialty"

    general = await add(hospital, {"specialty_code": "general_medicine"})
    decided = await hospital.world.client.post(
        f"{one(general.json()['id'])}/doctors", json={"doctor_id": str(unmatched)}
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["doctor_count"] == 1
    assert (await hospital.world.client.get(f"{DEPARTMENTS}/mapping-review")).json()["items"] == [waiting]
    assert len(await hospital.audit(hospital.world.north, "department.doctor_linked")) == 1


async def test_ac3_a_department_in_use_is_deactivated_instead_of_deleted(hospital: Hospitals) -> None:
    for name in ("Dr Iyer", "Dr Menon", "Dr Shah"):
        await doctor(hospital, "Orthopaedics", name)
    created = await add(
        hospital, {"specialty_code": "orthopaedics", "branch_ids": [str(hospital.ids["main"])]}
    )
    department = created.json()
    assert department["doctor_count"] == 3
    patient, appointment = uuid.uuid7(), uuid.uuid7()
    await hospital.run(
        hospital.world.north,
        "insert into patients (id, phone, full_name, consent_at, consent_source, registered_via) "
        "values (:id, '+12025550147', 'Ravi Nair', now(), 'staff_verbal', 'staff')",
        id=patient,
    )
    start = datetime.now(UTC) + timedelta(days=3)
    [linked] = await hospital.run(hospital.world.north, "select doctor_id from doctor_departments limit 1")
    await hospital.run(
        hospital.world.north,
        "insert into appointments (id, doctor_id, branch_id, department_id, patient_id, start_time, "
        "end_time, status, source) values (:id, :doctor, :branch, :department, :patient, :start, :end, "
        "'booked', 'staff')",
        id=appointment,
        doctor=linked.doctor_id,
        branch=hospital.ids["main"],
        department=uuid.UUID(department["id"]),
        patient=patient,
        start=start,
        end=start + timedelta(minutes=15),
    )

    refused = await hospital.world.client.delete(one(department["id"]))
    assert (refused.status_code, refused.json()["code"], refused.json()["doctors"]) == (
        409,
        "DEPARTMENT_IN_USE",
        3,
    )
    deactivated = await hospital.patch(one(department["id"]), {"status": "inactive"}, created.headers["ETag"])
    assert (deactivated.status_code, deactivated.json()["status"]) == (200, "inactive"), deactivated.text
    service = hospital.departments()
    with tenant_scope(staff_context(hospital.world.north, hospital.world.staff[hospital.world.north])):
        assert await service.active_at(hospital.ids["main"]) == [], "hidden from new bookings"
    [kept] = await hospital.run(
        hospital.world.north, "select status, department_id from appointments where id = :id", id=appointment
    )
    assert (kept.status, kept.department_id) == ("booked", uuid.UUID(department["id"]))
    assert len(await hospital.audit(hospital.world.north, "department.deactivated")) == 1

    unused = await add(hospital, {"specialty_code": "dentistry"})
    gone = await hospital.world.client.delete(one(unused.json()["id"]))
    assert gone.status_code == 204, gone.text
    assert len(await hospital.audit(hospital.world.north, "department.deleted")) == 1


async def test_ac5_another_tenants_department_is_not_found_and_logged(hospital: Hospitals) -> None:
    south_department = uuid.uuid7()
    await hospital.run(
        hospital.world.south,
        "insert into departments (id, code, name) values (:id, 'cardiology', 'Cardiology')",
        id=south_department,
    )
    with capture_logs() as logs:
        write = await hospital.patch(one(south_department), {"name": "Mine"}, '"1"')
        removed = await hospital.world.client.delete(one(south_department))
        foreign_branch = await add(
            hospital, {"specialty_code": "ent", "branch_ids": [str(hospital.ids["chennai"])]}
        )
    assert (write.status_code, removed.status_code, foreign_branch.status_code) == (404, 404, 404)
    denied = [line for line in logs if line["event"] == "security.cross_tenant_denied"]
    assert [line["entity"] for line in denied] == ["department", "department", "branch"]
    [row] = await hospital.run(hospital.world.south, "select name from departments")
    assert row.name == "Cardiology"
    assert await hospital.run(hospital.world.north, "select 1 from departments") == []
