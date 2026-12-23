"""Staff API administration: IMP-01..05, E6-S3, E6-S6, E7-S2-AC3, E5-S1-AC3, E4-S4 (docs/api/staff-api.md)."""

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import Appointment, AuditLog, Doctor, Notification, OutboxEvent
from clinic.org.infra.models import DoctorBranch
from clinic.services.doctors import DoctorService
from clinic.shared.tenancy import TENANT_1_ID, TENANT_1_MAIN_BRANCH_ID

from .api_harness import add_staff, api_client, login
from .factories import add_schedule, make_appointment, make_clinic_settings, make_doctor, make_patient

Factory = async_sessionmaker[AsyncSession]
IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2030, 1, 14, 8, 0, tzinfo=IST)  # Monday
pytestmark = pytest.mark.usefixtures("seeded_platform")


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2030, 1, day, hour, minute, tzinfo=IST)


async def _clinic(session_factory: Factory) -> Doctor:
    async with session_factory() as session:
        await make_clinic_settings(session)
        doctor = await make_doctor(session, name="Dr. Meera Iyer")
        await add_schedule(session, doctor, 2, time(9), time(11))  # Wednesday
        await session.commit()
    await add_staff(session_factory, "admin", "admin")
    await add_staff(session_factory, "riya", "receptionist")
    return doctor


async def test_doctors_can_be_added_edited_and_deactivated(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        created = await client.post(
            "/api/v1/doctors", json={"name": "Dr. Kavya Rao", "specialty": "Dermatologist"}, headers=csrf
        )
        doctor_id = created.json()["id"]
        renamed = await client.patch(
            f"/api/v1/doctors/{doctor_id}", json={"specialty": "Skin specialist"}, headers=csrf
        )
        await client.patch(f"/api/v1/doctors/{doctor_id}", json={"active": False}, headers=csrf)
    assert created.status_code == 201
    assert renamed.json()["specialty"] == "Skin specialist"
    names = [d.name for d in await DoctorService(session_factory).list_active()]
    assert "Dr. Kavya Rao" not in names, "E2-S1-AC2: inactive doctors disappear from the bot"


async def test_the_weekly_roster_of_a_branch_is_replaced_with_its_version_and_validated(
    settings: Settings, session_factory: Factory
) -> None:
    """E01-S04 routes on the Phase 1 paths: a save names its branch and carries If-Match (E6-S3-AC1, AC2)."""
    doctor = await _clinic(session_factory)
    async with session_factory() as session:
        session.add(DoctorBranch(doctor_id=doctor.id, branch_id=TENANT_1_MAIN_BRANCH_ID))
        await session.commit()
    branch = str(TENANT_1_MAIN_BRANCH_ID)
    good = [
        {"weekday": 0, "start": "09:00", "end": "13:00", "slot_minutes": 20},
        {"weekday": 0, "start": "14:00", "end": "17:00", "slot_minutes": 20},
    ]
    path = f"/api/v1/doctors/{doctor.id}/schedule"
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        before = await client.get(path)
        tag = {**csrf, "If-Match": before.headers["etag"]}
        unversioned = await client.put(path, json={"branch_id": branch, "sessions": good}, headers=csrf)
        saved = await client.put(path, json={"branch_id": branch, "sessions": good}, headers=tag)
        stale = await client.put(path, json={"branch_id": branch, "sessions": good}, headers=tag)
        tag = {**csrf, "If-Match": saved.headers["etag"]}
        backwards = await client.put(
            path,
            json={"branch_id": branch, "sessions": [{**good[0], "weekday": 1, "end": "09:00"}]},
            headers=tag,
        )
        overlapping = await client.put(
            path,
            json={"branch_id": branch, "sessions": [good[0], {**good[1], "start": "12:00"}]},
            headers=tag,
        )
        read = await client.get(path, params={"branch_id": branch})
        slots = await client.get(
            "/api/v1/availability", params={"doctor_id": str(doctor.id), "date": "2030-01-21"}
        )
    assert (unversioned.status_code, unversioned.json()["code"]) == (428, "PRECONDITION_REQUIRED")
    assert saved.status_code == 200, saved.text
    assert [each["branch_id"] for each in saved.json()["roster"]["branches"]] == [branch]
    assert (stale.status_code, stale.json()["code"]) == (412, "PRECONDITION_FAILED")
    for refused in (backwards, overlapping):
        assert (refused.status_code, refused.json()["code"]) == (422, "VALIDATION_ERROR"), refused.text
    shown = [(e["weekday"], e["start"], e["end"], e["slot_minutes"]) for e in read.json()["sessions"]]
    assert sorted(shown) == [(0, "09:00", "13:00", 20), (0, "14:00", "17:00", 20)]
    labels = [s["time_label"] for s in slots.json()["slots"]]
    assert labels[:3] == ["9:00 AM", "9:20 AM", "9:40 AM"], (
        "E6-S3-AC1: the bot offers slots on the new pattern"
    )


async def test_leave_lists_affected_bookings_and_needs_confirmation(
    settings: Settings, session_factory: Factory
) -> None:
    doctor = await _clinic(session_factory)
    async with session_factory() as session:
        linked = await make_patient(session, telegram_user_id=4242)
        walk_in = await make_patient(session)
        first = await make_appointment(session, doctor=doctor, patient=linked, start=at(16, 9))
        second = await make_appointment(session, doctor=doctor, patient=walk_in, start=at(16, 10))
        await session.commit()
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        preview = await client.post(
            f"/api/v1/doctors/{doctor.id}/leaves/preview", json={"date": "2030-01-16"}, headers=csrf
        )
        unconfirmed = await client.post(
            f"/api/v1/doctors/{doctor.id}/leaves",
            json={"date": "2030-01-16", "reason": "Conference", "confirm_affected": False},
            headers=csrf,
        )
        confirmed = await client.post(
            f"/api/v1/doctors/{doctor.id}/leaves",
            json={"date": "2030-01-16", "reason": "Conference", "confirm_affected": True},
            headers=csrf,
        )
        leaves = (await client.get(f"/api/v1/doctors/{doctor.id}/leaves")).json()["items"]
    assert sorted(a["reference"] for a in preview.json()["affected"]) == sorted([first.ref, second.ref])
    assert unconfirmed.status_code == 409
    assert unconfirmed.json()["error"]["details"]["affected"] == preview.json()["affected"]
    assert confirmed.status_code == 201
    assert sorted(a["status"] for a in confirmed.json()["cancelled"]) == ["cancelled", "cancelled"]
    assert [(leave["date"], leave["reason"]) for leave in leaves] == [("2030-01-16", "Conference")]
    async with session_factory() as session:
        notices = (await session.scalars(select(Notification))).all()
        statuses = {a.id: a.status for a in (await session.scalars(select(Appointment))).all()}
    assert [(n.appointment_id, n.kind) for n in notices] == [(first.id, "doctor_leave")], (
        "E4-S4: only linked patients"
    )
    assert statuses == {first.id: "cancelled", second.id: "cancelled"}


async def test_faq_entries_are_managed_and_validated(settings: Settings, session_factory: Factory) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        created = await client.post(
            "/api/v1/faq",
            json={"topic": "parking", "aliases": ["car"], "answer": "Basement parking."},
            headers=csrf,
        )
        entry_id = created.json()["id"]
        updated = await client.patch(
            f"/api/v1/faq/{entry_id}", json={"answer": "Level 2 parking."}, headers=csrf
        )
        bad_topic = await client.post(
            "/api/v1/faq", json={"topic": "Bad Topic!", "aliases": [], "answer": "x"}, headers=csrf
        )
        duplicate = await client.post(
            "/api/v1/faq", json={"topic": "parking", "aliases": [], "answer": "Again."}, headers=csrf
        )
        other = await client.post(
            "/api/v1/faq", json={"topic": "wifi", "aliases": [], "answer": "Ask reception."}, headers=csrf
        )
        renamed_onto = await client.patch(
            f"/api/v1/faq/{other.json()['id']}", json={"topic": "parking"}, headers=csrf
        )
        await client.delete(f"/api/v1/faq/{other.json()['id']}", headers=csrf)
        listed = (await client.get("/api/v1/faq")).json()["items"]
        deleted = await client.delete(f"/api/v1/faq/{entry_id}", headers=csrf)
    assert created.status_code == 201
    assert updated.json()["answer"] == "Level 2 parking."
    assert bad_topic.status_code == 422
    assert (duplicate.status_code, duplicate.json()["error"]["code"]) == (409, "CONFLICT")
    assert renamed_onto.status_code == 409
    assert [e["topic"] for e in listed] == ["parking"]
    assert deleted.status_code == 204


async def test_settings_can_be_read_and_changed_with_validation(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        current = (await client.get("/api/v1/settings")).json()
        changed = await client.patch(
            "/api/v1/settings", json={"cutoff_minutes": 180, "emergency_number": "108"}, headers=csrf
        )
        bad_zone = await client.patch("/api/v1/settings", json={"timezone": "Mars/Base"}, headers=csrf)
        bad_parts = await client.patch("/api/v1/settings", json={"morning_end": "18:00"}, headers=csrf)
    assert current["clinic_name"] == "Demo Family Clinic"
    assert (changed.json()["cutoff_minutes"], changed.json()["emergency_number"]) == (180, "108")
    assert bad_zone.status_code == 422
    assert bad_parts.status_code == 422, "morning must end before the afternoon ends"


async def test_a_settings_change_raises_settings_changed_per_changed_section(
    settings: Settings, session_factory: Factory
) -> None:
    """Caches drop the tenant's settings, so the next message uses the new emergency phrases."""
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        current = (await client.get("/api/v1/settings")).json()
        same = await client.patch(
            "/api/v1/settings", json={"cutoff_minutes": current["cutoff_minutes"]}, headers=csrf
        )
        phrases = [*current["emergency_phrases"], "cannot breathe at all"]
        changed = await client.patch(
            "/api/v1/settings", json={"emergency_phrases": phrases, "cutoff_minutes": 150}, headers=csrf
        )
    assert (same.status_code, changed.status_code) == (200, 200)
    async with session_factory() as session:
        events = (
            await session.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == "tenant.settings_changed")
            )
        ).all()
    assert sorted(event.payload["section"] for event in events) == ["booking", "emergency"]
    assert {event.payload["scope"] for event in events} == {"tenant"}


async def test_audit_log_is_paginated_and_filtered_for_admins(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        await login(client, "admin")
        page = (await client.get("/api/v1/audit", params={"action": "staff.login", "page_size": 1})).json()
    assert page["page_size"] == 1
    assert page["total"] >= 1
    assert [row["action"] for row in page["items"]] == ["staff.login"]
    fields = "id ts actor_type actor_id patient_id action args result latency_ms request_id"
    assert set(page["items"][0]) == set(fields.split())


async def test_weekly_metrics_count_by_source_and_rate_no_shows(
    settings: Settings, session_factory: Factory
) -> None:
    doctor = await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        await login(client, "admin")
        empty = (await client.get("/api/v1/metrics/weekly", params={"week_start": "2030-01-07"})).json()
    assert empty["bookings_by_source"] == {"bot": 0, "staff": 0}
    assert empty["per_doctor"][0]["no_show_rate"] == 0, "E6-S6-AC2: zeros, never an error"
    async with session_factory() as session:
        patient = await make_patient(session)
        for day, status in ((7, "completed"), (8, "completed"), (9, "no_show"), (10, "completed")):
            appointment = await make_appointment(
                session, doctor=doctor, patient=patient, start=at(day, 9), status="booked"
            )
            appointment.status = status
            appointment.created_at = at(day - 1, 12)
        walk_in = await make_appointment(session, doctor=doctor, patient=patient, start=at(11, 10))
        walk_in.source, walk_in.status = "staff", "cancelled"
        walk_in.cancelled_at, walk_in.cancelled_by_kind = at(10, 18), "staff"
        await make_appointment(session, doctor=doctor, patient=patient, start=at(14, 9))  # next week
        await session.commit()
    async with api_client(settings, session_factory, lambda: NOW) as client:
        await login(client, "admin")
        week = (await client.get("/api/v1/metrics/weekly", params={"week_start": "2030-01-07"})).json()
    [row] = week["per_doctor"]
    assert (row["completed"], row["no_show"], row["no_show_rate"]) == (3, 1, 0.25)
    assert week["bookings_by_source"] == {"bot": 4, "staff": 1}, "E6-S6-AC1: by source, this week only"
    assert week["cancellations"] == 1


async def test_staff_users_are_provisioned_and_unlocked_by_admins(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        weak = await client.post(
            "/api/v1/staff-users",
            json={"username": "neha", "display_name": "Neha", "role": "receptionist", "password": "short"},
            headers=csrf,
        )
        created = await client.post(
            "/api/v1/staff-users",
            json={
                "username": "neha",
                "display_name": "Neha",
                "role": "receptionist",
                "password": "a long enough pass",
            },
            headers=csrf,
        )
        for _ in range(5):
            await client.post("/api/v1/auth/login", json={"username": "riya", "password": "wrong password!"})
        users = (await client.get("/api/v1/staff-users")).json()["items"]
        riya = next(u for u in users if u["username"] == "riya")
        unlocked = await client.post(f"/api/v1/staff-users/{riya['id']}/unlock", headers=csrf)
        relogin = await client.post(
            "/api/v1/auth/login", json={"username": "riya", "password": "front desk password"}
        )
    assert weak.status_code == 422
    assert created.status_code == 201
    assert created.json()["role"] == "receptionist"
    assert "password" not in created.text.lower()
    assert unlocked.status_code == 200
    assert relogin.status_code == 200


async def test_a_taken_username_is_a_conflict_not_a_server_error(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        duplicate = await client.post(
            "/api/v1/staff-users",
            json={
                "username": "Riya",  # usernames are unique ignoring case; "riya" already exists
                "display_name": "Another Riya",
                "role": "receptionist",
                "password": "a long enough pass",
            },
            headers=csrf,
        )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["error"]["code"] == "CONFLICT"
    assert "already" in duplicate.json()["error"]["message"].lower()


async def test_a_new_role_or_a_switched_off_account_ends_the_users_sessions(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with (
        api_client(settings, session_factory, lambda: NOW) as admin,
        api_client(settings, session_factory, lambda: NOW) as front_desk,
    ):
        csrf = await login(admin, "admin")
        users = (await admin.get("/api/v1/staff-users")).json()["items"]
        riya = f"/api/v1/staff-users/{next(u['id'] for u in users if u['username'] == 'riya')}"
        seen = []
        for changes in ({"role": "receptionist"}, {"role": "admin"}, {"active": False}):
            await login(front_desk, "riya")
            changed = await admin.patch(riya, json=changes, headers=csrf)
            assert changed.status_code == 200, changed.text
            if changes == {"active": False}:
                await admin.patch(riya, json={"active": True}, headers=csrf)
            seen.append((await front_desk.get("/api/v1/auth/me")).status_code)
    assert seen == [200, 401, 401], "the same role changes nothing; the other two end the session for good"


async def test_password_reset_ends_the_users_existing_sessions(
    settings: Settings, session_factory: Factory
) -> None:
    await _clinic(session_factory)
    async with (
        api_client(settings, session_factory, lambda: NOW) as admin,
        api_client(settings, session_factory, lambda: NOW) as front_desk,
    ):
        csrf = await login(admin, "admin")
        await login(front_desk, "riya")
        before = await front_desk.get("/api/v1/auth/me")
        users = (await admin.get("/api/v1/staff-users")).json()["items"]
        riya = next(u for u in users if u["username"] == "riya")
        reset = await admin.patch(
            f"/api/v1/staff-users/{riya['id']}", json={"password": "a brand new passphrase"}, headers=csrf
        )
        after = await front_desk.get("/api/v1/auth/me")
        admin_still_in = await admin.get("/api/v1/auth/me")
    assert (before.status_code, reset.status_code) == (200, 200)
    assert after.status_code == 401, "a reset password must sign out sessions opened with the old one"
    assert admin_still_in.status_code == 200


async def test_faq_and_staff_lists_are_paginated(settings: Settings, session_factory: Factory) -> None:
    await _clinic(session_factory)
    async with api_client(settings, session_factory, lambda: NOW) as client:
        csrf = await login(client, "admin")
        for topic in ("parking", "wifi"):
            await client.post(
                "/api/v1/faq", json={"topic": topic, "aliases": [], "answer": "Ask us."}, headers=csrf
            )
        faq = (await client.get("/api/v1/faq", params={"page": 2, "page_size": 1})).json()
        staff = (await client.get("/api/v1/staff-users", params={"page": 1, "page_size": 100})).json()
        too_big = await client.get("/api/v1/faq", params={"page_size": 101})
    assert (faq["page"], faq["page_size"], faq["total"]) == (2, 1, 2)
    assert [e["topic"] for e in faq["items"]] == ["wifi"]
    assert (staff["total"], sorted(u["username"] for u in staff["items"])) == (2, ["admin", "riya"])
    assert too_big.status_code == 422


async def test_audit_dates_are_whole_days_in_clinic_time(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    await _clinic(session_factory)
    # Only the owner can stamp an audit row's time (revision 0047): the application cannot backdate one.
    async with AsyncSession(migrator_engine) as session, session.begin():
        await session.execute(text("select set_config('app.tenant_id', :t, true)"), {"t": str(TENANT_1_ID)})
        for moment in (at(6, 23, 30), at(7, 0, 15), at(7, 23, 45), at(8, 0, 5)):
            session.add(AuditLog(ts=moment, actor_type="system", action="test.marker", result="OK"))
    async with api_client(settings, session_factory, lambda: NOW) as client:
        await login(client, "admin")
        page = (
            await client.get(
                "/api/v1/audit", params={"action": "test.marker", "from": "2030-01-07", "to": "2030-01-07"}
            )
        ).json()
    stamps = sorted(datetime.fromisoformat(item["ts"]).astimezone(IST) for item in page["items"])
    assert stamps == [at(7, 0, 15), at(7, 23, 45)], "both bounds are inclusive days in the clinic time zone"
