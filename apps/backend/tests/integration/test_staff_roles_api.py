"""Roles with a branch, through the real API and database (P3-S05; P2-S02-AC1). North Hospital has a main
building and Whitefield; each desk works at one of them.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from .api_harness import api_client
from .test_staff_sign_in_api import ME, SWITCH, World, world
from .test_tenant_foundation import schema_tx

__all__ = ["world"]

IST = ZoneInfo("Asia/Kolkata")
STAFF, ROLES, SETTINGS = "/api/v1/staff", "/api/v1/roles", "/api/v1/settings"
MAIN, WHITEFIELD = "main", "whitefield"
PLACES = """
insert into branches (id, code, name, kind, address, city, state_code, pincode, phone, status) values
 (:main, 'main', 'Main', 'hospital', '1 Hill Road', 'Bengaluru', 'KA', '560001', '+12025550100', 'active'),
 (:whitefield, 'whitefield', 'Whitefield', 'hospital', '2 Lake Road', 'Bengaluru', 'KA', '560066',
  '+12025550101', 'active');
insert into tenant_counters (counter, prefix) values ('appointment', 'NTH');
insert into departments (id, code, name) values (:cardiology, 'cardiology', 'Cardiology');
insert into branch_departments (branch_id, department_id) values (:whitefield, :cardiology);
insert into doctors (id, name, specialty) values (:doctor_main, 'Dr Main', 'General'),
 (:doctor_whitefield, 'Dr Whitefield', 'Cardiology');
insert into doctor_branches (doctor_id, branch_id) values (:doctor_main, :main),
 (:doctor_whitefield, :whitefield);
insert into doctor_schedules (doctor_id, branch_id, weekday, start_time, end_time)
 select d.doctor_id, d.branch_id, g, '00:00', '23:45' from doctor_branches d, generate_series(0, 6) g;
insert into patients (id, phone, full_name, consent_at, consent_source, registered_via)
 values (:patient, '+12025550142', 'Ravi Nair', now(), 'staff_verbal', 'staff');
insert into clinic_settings (clinic_name, phone, address, staff_hours_text, timezone, emergency_number)
 values ('North Hospital', '+12025550100', '1 Hill Road', '9 to 5', 'Asia/Kolkata', '112')
"""
BOOKED = text(
    "insert into appointments (id, doctor_id, branch_id, patient_id, start_time, end_time, status, source) "
    "values (:id, :doctor, :branch, :patient, :start, :end, 'booked', 'staff')"
)


@dataclass
class Hospital:
    """North Hospital as Asha, its chain admin, sees it; `desk` opens a browser for a colleague."""

    world: World
    factory: async_sessionmaker[AsyncSession]
    ids: dict[str, uuid.UUID]
    tomorrow: datetime

    async def run(self, sql: str, **values: Any) -> list[Any]:
        async with schema_tx(
            self.world.tenants, self.world.settings.db_test_schema, self.world.north
        ) as conn:
            result = await conn.execute(text(sql), values)
            return list(result.all()) if result.returns_rows else []

    async def version(self, client: httpx.AsyncClient, staff_id: uuid.UUID) -> str:
        answer = await client.get(f"{STAFF}/{staff_id}")
        assert answer.status_code == 200, answer.text
        return answer.headers["ETag"]

    async def give(
        self,
        client: httpx.AsyncClient,
        staff_id: uuid.UUID,
        *roles: dict[str, Any],
        version: str | None = None,
    ) -> httpx.Response:
        version = version or await self.version(client, staff_id)
        return await client.put(
            f"{STAFF}/{staff_id}/roles", json={"roles": list(roles)}, headers={"If-Match": version}
        )

    async def hire(self, username: str, *roles: dict[str, Any]) -> uuid.UUID:
        staff_id = await self.world.add_person(
            self.world.north, username, f"{username}@sunrise.example", "receptionist"
        )
        if roles:
            assert (await self.give(self.world.client, staff_id, *roles)).status_code == 200
        return staff_id

    @asynccontextmanager
    async def desk(self, username: str) -> AsyncIterator[httpx.AsyncClient]:
        async with api_client(self.world.settings, self.factory, mail=self.world.mail) as client:
            await self.world.sign_in(client, f"{username}@sunrise.example")
            yield client

    def role(self, code: str, branch: str | None = None, department: str | None = None) -> dict[str, Any]:
        place = {"branch_id": str(self.ids[branch])} if branch else {}
        return {"role": code, **place, **({"department_id": str(self.ids[department])} if department else {})}


@pytest.fixture
async def hospital(world: World, session_factory: async_sessionmaker[AsyncSession]) -> Hospital:
    names = (
        MAIN,
        WHITEFIELD,
        "cardiology",
        "doctor_main",
        "doctor_whitefield",
        "patient",
        "seen_main",
        "seen_whitefield",
    )
    ids = {name: uuid.uuid7() for name in names}
    tomorrow = (datetime.now(IST) + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    hospital = Hospital(world, session_factory, ids, tomorrow)
    for statement in PLACES.split(";\n"):
        await hospital.run(statement, **{k: v for k, v in ids.items() if f":{k}" in statement})
    async with schema_tx(world.tenants, world.settings.db_test_schema, world.north) as conn:
        for branch in (MAIN, WHITEFIELD):
            await conn.execute(
                BOOKED,
                {
                    "id": ids[f"seen_{branch}"],
                    "doctor": ids[f"doctor_{branch}"],
                    "branch": ids[branch],
                    "patient": ids["patient"],
                    "start": tomorrow,
                    "end": tomorrow + timedelta(minutes=15),
                },
            )
    await world.sign_in()
    asha = world.staff[world.north]
    # The first chain admin comes from onboarding, not from a screen.
    assert (await world.client.get(ROLES)).status_code == 200
    await hospital.run(
        "insert into memberships (staff_user_id, role_id) "
        "select :asha, id from roles where code = 'chain_admin'",
        asha=asha,
    )
    return hospital


async def test_a_desk_works_at_its_own_branch_only(hospital: Hospital) -> None:
    """P3-S05-AC2 and AC3: lists, single objects and booking follow the branch of the role."""
    ids = hospital.ids
    await hospital.hire("neha", hospital.role("front_desk_executive", WHITEFIELD))
    day = hospital.tomorrow.date().isoformat()
    async with hospital.desk("neha") as desk:
        me = (await desk.get(ME)).json()
        schedule = (await desk.get("/api/v1/schedule", params={"date": day})).json()
        doctors = (await desk.get("/api/v1/doctors")).json()
        other = await desk.post(
            f"/api/v1/appointments/{ids['seen_main']}/cancel", json={"reason": "Asked to"}
        )
        own = await desk.post(
            f"/api/v1/appointments/{ids['seen_whitefield']}/cancel", json={"reason": "Asked to"}
        )
        noon = {
            "patient": {"id": str(ids["patient"])},
            "start": hospital.tomorrow.replace(hour=12).isoformat(),
        }
        elsewhere, here = [
            await desk.post("/api/v1/appointments", json={**noon, "doctor_id": str(ids[doctor])})
            for doctor in ("doctor_main", "doctor_whitefield")
        ]
        with capture_logs() as logs:
            settings = await desk.patch(SETTINGS, json={"phone": "+12025550199"})
        people = await desk.get(STAFF)
    assert [(branch["name"], [d["name"] for d in branch["departments"]]) for branch in me["branches"]] == [
        ("Whitefield", ["Cardiology"])
    ]
    assert me["scopes"] == [
        {"role": "front_desk_executive", "branch_id": str(ids[WHITEFIELD]), "department_id": None}
    ]
    assert [each["name"] for each in schedule["doctors"]] == ["Dr Whitefield"]
    assert [each["name"] for each in doctors["items"]] == ["Dr Whitefield"]
    assert (other.status_code, own.status_code) == (404, 200), other.text + own.text
    assert (elsewhere.status_code, here.status_code) == (404, 201), elsewhere.text + here.text
    assert (settings.status_code, people.status_code) == (403, 403)
    denied = [each for each in logs if each["event"] == "access_denied"]
    assert [each["permission"] for each in denied] == ["settings.write"]
    states = await hospital.run("select id, status, branch_id from appointments order by created_at, id")
    assert {row.id: row.status for row in states if row.id == ids["seen_main"]} == {
        ids["seen_main"]: "booked"
    }
    assert str(states[-1].branch_id) == str(ids[WHITEFIELD]), "a booking remembers its branch"


async def test_a_branch_admin_gives_only_what_is_theirs_to_give(hospital: Hospital) -> None:
    """P3-S05-AC4, P3-S06-AC3: the scope of a grant, one winner of two, and the end of the sessions."""
    desk_here = hospital.role("front_desk_executive", WHITEFIELD)
    nurse_here = hospital.role("nurse", WHITEFIELD, "cardiology")
    vikram = await hospital.hire("vikram", hospital.role("branch_admin", WHITEFIELD))
    neha = await hospital.hire("neha", desk_here)
    ravi = await hospital.hire("ravi", hospital.role("front_desk_executive", MAIN))
    async with hospital.desk("vikram") as admin, hospital.desk("neha") as desk:
        seen = (await admin.get(STAFF)).json()["items"]
        version = await hospital.version(admin, neha)
        refused = [
            await hospital.give(admin, neha, desk_here, hospital.role("chain_admin"), version=version),
            await hospital.give(admin, neha, hospital.role("front_desk_executive", MAIN), version=version),
            await hospital.give(admin, neha, hospital.role("front_desk_executive"), version=version),
            await hospital.give(admin, vikram, desk_here, version='"1"'),
        ]
        unseen = await hospital.give(admin, ravi, desk_here, version='"1"')
        blind = await admin.put(f"{STAFF}/{neha}/roles", json={"roles": []})
        assert (await desk.get(ME)).status_code == 200
        twice = await asyncio.gather(
            *(hospital.give(admin, neha, desk_here, nurse_here, version=version) for _ in range(2))
        )
        after = await desk.get(ME)
    assert [(each["display_name"], len(each["roles"])) for each in seen] == [("Asha Rao", 1)] * 2
    assert {each["id"] for each in seen} == {str(vikram), str(neha)}
    assert [each.status_code for each in refused] == [403] * 4
    assert (unseen.status_code, blind.status_code) == (404, 428)
    assert sorted(each.status_code for each in twice) == [200, 412]
    assert after.status_code == 401, "she signs in again and then has the new role"
    rows = await hospital.run(
        "select r.code, m.status, m.department_id from memberships m join roles r on r.id = m.role_id "
        "where m.staff_user_id = :neha and m.status = 'active' order by r.code",
        neha=neha,
    )
    assert [tuple(row) for row in rows] == [
        ("front_desk_executive", "active", None),
        ("nurse", "active", hospital.ids["cardiology"]),
    ]
    audited = await hospital.run(
        "select args_json ->> 'role' as role from audit_log where action = 'membership.granted' "
        "and actor_id = :vikram",
        vikram=str(vikram),
    )
    assert [row.role for row in audited] == ["nurse"]
    events = await hospital.run(
        "select payload from outbox_events where event_type = 'session.revoked' order by id desc limit 1"
    )
    assert str(neha) in str(events[0].payload)


async def test_another_hospital_never_meets_these_people_places_or_settings(hospital: Hospital) -> None:
    """P2-S02-AC1 and the review of slice 1: one process, two hospitals, inside the settings' cache time."""
    world, client = hospital.world, hospital.world.client
    asha_south = world.staff[world.south]
    async with schema_tx(world.tenants, world.settings.db_test_schema, world.south) as conn:
        await conn.execute(text("update staff_users set role = 'admin' where id = :id"), {"id": asha_south})
        await conn.execute(
            text(
                "insert into clinic_settings (clinic_name, phone, address, staff_hours_text, timezone, "
                "emergency_number) values ('South Hospital', '+12025550177', '9 Sea Road', '8 to 8', "
                "'Asia/Dubai', '112')"
            )
        )
    neha = await hospital.hire("neha")
    page = (await client.get(STAFF, params={"limit": 1})).json()
    rest = (await client.get(STAFF, params={"limit": 1, "cursor": page["next_cursor"]})).json()
    people = {each["id"] for each in (*page["items"], *rest["items"])}
    here = (await client.get("/api/v1/clinic/today")).json()
    switched = await client.post(SWITCH, json={"tenant_id": str(world.south)})
    client.headers["X-CSRF-Token"] = switched.json()["csrf_token"]
    there = (await client.get("/api/v1/clinic/today")).json()
    foreign = await client.get(f"{STAFF}/{neha}")
    cursor = await client.get(STAFF, params={"cursor": page["next_cursor"]})
    granted = await client.put(f"{STAFF}/{neha}/roles", json={"roles": []}, headers={"If-Match": '"1"'})
    assert people == {str(neha), str(world.staff[world.north])}
    assert rest["next_cursor"] is None
    assert (here["timezone"], there["timezone"]) == ("Asia/Kolkata", "Asia/Dubai")
    assert switched.json()["branches"] == []
    assert (foreign.status_code, granted.status_code) == (404, 404)
    assert (cursor.status_code, cursor.json()["code"]) == (422, "INVALID_CURSOR")
    assert (await client.get(STAFF)).json()["items"][0]["id"] == str(asha_south)


async def test_a_phase1_admin_keeps_every_right_and_the_first_grant_writes_it_down(
    hospital: Hospital,
) -> None:
    """P3-S05-AC6: without a membership the Phase 1 role counts; the first change replaces it for good."""
    neha = await hospital.hire("neha")
    async with hospital.desk("neha") as desk:
        before = (await desk.get(ME)).json()
    assert [each["role"] for each in before["scopes"]] == ["front_desk_executive"]
    assert (await hospital.give(hospital.world.client, neha)).status_code == 200
    async with hospital.desk("neha") as desk:
        after = (await desk.get(ME)).json()
        closed = await desk.get("/api/v1/doctors")
    assert (after["scopes"], after["permissions"]) == ([], []), "no role is left, and the old one is not back"
    assert closed.status_code == 403
    rows = await hospital.run("select status from memberships where staff_user_id = :neha", neha=neha)
    assert [row.status for row in rows] == ["ended"]
