"""Doctor profiles through the real app (E09-S01-T02): a draft is published only by a second person with
profile.publish (AC1), the registration badge needs a recorded check by someone other than the editor (AC3),
another tenant's doctor is 404 and logged (AC5), and every change is audited with hashes, IP and user agent
(AC6)."""

import uuid

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from structlog.testing import capture_logs

from clinic.config import Settings
from clinic.db.models import AuditLog, Doctor, OutboxEvent, StaffUser

from ..api_harness import add_staff, api_client, login
from ..scheduling.chain import NOW, build_chain
from ..test_identity_tables import add_tenant_b
from ..test_tenant_foundation import TENANT_B_ID, schema_tx

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
COMPLETE = {
    "qualifications": "MBBS, MS (Orthopaedics)",
    "registration_council": "Karnataka Medical Council",
    "registration_number": "KMC-123456",
    "hpr_id": "71-1234-5678-9012",
    "languages": ["en", "kn", "hi-IN"],
}


async def name_entered(session_factory: Factory, doctor_id: uuid.UUID, username: str) -> None:
    """The chain inserts its doctors directly, so nobody is recorded as having entered their names."""
    async with session_factory() as session:
        user = await session.scalar(select(StaffUser.id).where(StaffUser.username == username))
        await session.execute(update(Doctor).where(Doctor.id == doctor_id).values(name_entered_by=user))
        await session.commit()


async def test_publish_needs_a_second_person_and_the_badge_a_recorded_check(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory, patients=0)
    await add_staff(session_factory, "boss", "admin")
    await add_staff(session_factory, "second", "admin")
    await add_staff(session_factory, "desk", "receptionist")
    await name_entered(session_factory, chain.rao, "boss")
    await add_tenant_b(migrator_engine, settings.db_test_schema)
    theirs = uuid.uuid7()
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_B_ID) as conn:
        await conn.execute(
            text("insert into doctors (id, tenant_id, name, specialty) values (:id, :t, 'Dr. B', 'ENT')"),
            {"id": theirs, "t": TENANT_B_ID},
        )
    url = f"/api/v1/doctors/{chain.rao}"
    agent = {"User-Agent": "profile-test-browser"}

    async with api_client(settings, session_factory, clock=lambda: NOW) as boss:
        boss.headers.update(agent)
        boss_csrf = await login(boss, "boss")
        start = await boss.get(f"{url}/profile")
        wrong = await boss.patch(
            f"{url}/profile", json={"languages": ["english!"]}, headers={**boss_csrf, "If-Match": '"1"'}
        )
        stale = await boss.patch(f"{url}/profile", json=COMPLETE, headers={**boss_csrf, "If-Match": '"99"'})
        edited = await boss.patch(
            f"{url}/profile",
            json={**COMPLETE, "qualifications": "MBBS, MS, No. 1 knee surgeon"},
            headers={**boss_csrf, "If-Match": start.headers["ETag"]},
        )
        reviewed = {"If-Match": edited.headers["ETag"]}
        own_publish = await boss.post(f"{url}/profile/publish", headers={**boss_csrf, **reviewed})
        own_check = await boss.post(
            f"{url}/registration-check",
            json={"public_register": "NMC IMR"},
            headers={**boss_csrf, **reviewed},
        )
        with capture_logs() as logs:
            foreign = [
                await boss.get(f"/api/v1/doctors/{theirs}/profile"),
                await boss.patch(
                    f"/api/v1/doctors/{theirs}/profile",
                    json={"qualifications": "Taken over"},
                    headers={**boss_csrf, "If-Match": '"1"'},
                ),
                await boss.post(
                    f"/api/v1/doctors/{theirs}/profile/publish", headers={**boss_csrf, "If-Match": '"1"'}
                ),
            ]
    async with api_client(settings, session_factory, clock=lambda: NOW) as desk:
        desk_publish = await desk.post(
            f"{url}/profile/publish", headers={**await login(desk, "desk"), **reviewed}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as second:
        blocked = await second.post(
            f"{url}/profile/publish", headers={**await login(second, "second"), **reviewed}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as boss:
        boss.headers.update(agent)
        cleaned = await boss.patch(
            f"{url}/profile",
            json={"qualifications": COMPLETE["qualifications"]},
            headers={**await login(boss, "boss"), "If-Match": edited.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as second:
        second.headers.update(agent)
        second_csrf = await login(second, "second")
        unseen = await second.post(f"{url}/profile/publish", headers={**second_csrf, **reviewed})
        published = await second.post(
            f"{url}/profile/publish", headers={**second_csrf, "If-Match": cleaned.headers["ETag"]}
        )
        again = await second.post(
            f"{url}/profile/publish", headers={**second_csrf, "If-Match": published.headers["ETag"]}
        )
        checked = await second.post(
            f"{url}/registration-check",
            json={"public_register": "NMC Indian Medical Register"},
            headers={**second_csrf, "If-Match": again.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as boss:
        boss.headers.update(agent)
        boss_csrf = await login(boss, "boss")
        renumbered = await boss.patch(
            f"{url}/profile",
            json={"registration_number": "KMC-654321"},
            headers={**boss_csrf, "If-Match": checked.headers["ETag"]},
        )

    assert start.status_code == 200, start.text
    assert (start.json()["status"], start.json()["registration_checked"]) == ("draft", False)
    assert [(b["branch_id"], b["weekday"]) for b in start.json()["opd_hours"]] == [
        (str(chain.whitefield), 0),
        (str(chain.koramangala), 1),
    ], "OPD hours come from the roster"
    assert wrong.status_code == 422
    assert [e["pointer"] for e in wrong.json()["errors"]] == ["/languages/0"]
    assert stale.status_code == 412
    assert edited.status_code == 200, edited.text
    assert (edited.json()["status"], edited.json()["edited_by_you"]) == ("draft", True), "AC1: saved as draft"
    assert (own_publish.status_code, own_publish.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert (own_check.status_code, own_check.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert (desk_publish.status_code, desk_publish.json()["code"]) == (403, "FORBIDDEN")
    assert blocked.status_code == 422, "E09-S06-AC1"
    assert [(e["pointer"], e["code"]) for e in blocked.json()["errors"]] == [
        ("/qualifications", "banned_claim")
    ]
    assert [(c["phrase"], c["rule"]) for c in blocked.json()["claims"]] == [("No. 1", "superlative")]
    assert cleaned.status_code == 200, cleaned.text
    assert (unseen.status_code, unseen.json()["code"]) == (412, "PRECONDITION_FAILED"), (
        "an approval of a version the approver never saw is refused"
    )
    assert published.status_code == 200, published.text
    body = published.json()
    assert (body["status"], body["edited_by_you"], body["registration_checked"]) == (
        "published",
        False,
        False,
    )
    assert body["slug"] == "dr-kavya-rao"
    assert again.json()["version"] == body["version"], "a second publish changes nothing"
    assert checked.status_code == 200, checked.text
    assert (checked.json()["registration_checked"], checked.json()["registration_check_register"]) == (
        True,
        "NMC Indian Medical Register",
    ), "AC3: the badge after a recorded check"
    assert renumbered.status_code == 200, renumbered.text
    assert (renumbered.json()["status"], renumbered.json()["registration_checked"]) == ("draft", False), (
        "a new number is unchecked and the edited profile leaves the patient pages until published again"
    )

    assert [(r.status_code, r.json()["code"]) for r in foreign] == [(404, "NOT_FOUND")] * 3, "AC5"
    denied = [line for line in logs if line["event"] == "security.cross_tenant_denied"]
    assert len(denied) == 3
    assert {(line["entity"], line["client_ip"]) for line in denied} == {("doctor", "127.0.0.1")}
    async with schema_tx(migrator_engine, settings.db_test_schema, TENANT_B_ID) as conn:
        unchanged = await conn.execute(
            text("select qualifications, profile_status from doctors where id = :id"), {"id": theirs}
        )
        assert list(unchanged) == [(None, "draft")]

    async with session_factory() as session:
        audit = (
            await session.execute(
                select(
                    AuditLog.action,
                    AuditLog.args_json,
                    AuditLog.before_hash,
                    AuditLog.after_hash,
                    AuditLog.ip,
                    AuditLog.user_agent,
                    AuditLog.request_id,
                )
                .where(AuditLog.entity_id == str(chain.rao))
                .order_by(AuditLog.ts, AuditLog.id)
            )
        ).all()
        events = await session.scalar(
            select(text("count(*)"))
            .select_from(OutboxEvent)
            .where(OutboxEvent.event_type == "doctor.changed")
        )
        doctor = await session.get(Doctor, chain.rao)
    assert [(row.action, row.args_json["change"]) for row in audit if "change" in row.args_json] == [
        ("doctor.profile_published", "edited"),
        ("doctor.profile_published", "edited"),
        ("doctor.profile_published", "published"),
        ("doctor.profile_published", "edited"),
    ], "AC6: edits and the publish; the refused publish writes nothing"
    assert [row.action for row in audit].count("doctor.registration_checked") == 1
    for row in audit:
        assert row.before_hash is not None
        assert row.after_hash is not None
        assert row.request_id
        assert str(row.ip) == "127.0.0.1"
        assert row.user_agent == "profile-test-browser"
        assert "KMC" not in str(row.args_json), "values are hashed, never written"
    assert events == 5
    assert doctor is not None
    assert doctor.registration_number == "KMC-654321"


async def test_nobody_checks_a_registration_value_they_entered(
    settings: Settings, session_factory: Factory
) -> None:
    """Security review: each registration value keeps who last entered it and a check never clears that, so X
    who entered the number cannot check it after Y checked it once and Z then changed only the council."""
    chain = await build_chain(session_factory, patients=0)
    for name in ("xavier", "yamini", "zubin"):
        await add_staff(session_factory, name, "admin")
    await name_entered(session_factory, chain.rao, "xavier")
    async with session_factory() as session:
        await session.execute(
            update(Doctor)
            .where(Doctor.id == chain.mehta)
            .values(registration_number="KMC-1", version=Doctor.version + 1)
        )
        await session.commit()
    url = f"/api/v1/doctors/{chain.rao}"
    register = {"public_register": "NMC Indian Medical Register"}

    async with api_client(settings, session_factory, clock=lambda: NOW) as x:
        x_csrf = await login(x, "xavier")
        start = await x.get(f"{url}/profile")
        entered = await x.patch(
            f"{url}/profile", json=COMPLETE, headers={**x_csrf, "If-Match": start.headers["ETag"]}
        )
        own = await x.post(
            f"{url}/registration-check",
            json=register,
            headers={**x_csrf, "If-Match": entered.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as y:
        y_csrf = await login(y, "yamini")
        unseen = await y.post(
            f"{url}/registration-check", json=register, headers={**y_csrf, "If-Match": start.headers["ETag"]}
        )
        checked = await y.post(
            f"{url}/registration-check",
            json=register,
            headers={**y_csrf, "If-Match": entered.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as z:
        z_csrf = await login(z, "zubin")
        council = await z.patch(
            f"{url}/profile",
            json={"registration_council": "National Medical Commission"},
            headers={**z_csrf, "If-Match": checked.headers["ETag"]},
        )
        by_z = await z.post(
            f"{url}/registration-check",
            json=register,
            headers={**z_csrf, "If-Match": council.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as x:
        by_x = await x.post(
            f"{url}/registration-check",
            json=register,
            headers={**await login(x, "xavier"), "If-Match": council.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as y:
        y_csrf = await login(y, "yamini")
        rechecked = await y.post(
            f"{url}/registration-check",
            json=register,
            headers={**y_csrf, "If-Match": council.headers["ETag"]},
        )
        legacy = await y.get(f"/api/v1/doctors/{chain.mehta}/profile")
        nobody_entered = await y.post(
            f"/api/v1/doctors/{chain.mehta}/registration-check",
            json=register,
            headers={**y_csrf, "If-Match": legacy.headers["ETag"]},
        )

    assert entered.status_code == 200, entered.text
    assert entered.json()["registration_entered_by_you"] is True
    assert (own.status_code, own.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert (unseen.status_code, unseen.json()["code"]) == (412, "PRECONDITION_FAILED")
    assert checked.status_code == 200, checked.text
    assert council.status_code == 200, council.text
    assert council.json()["registration_checked"] is False, "a changed council needs a new check"
    assert (by_z.status_code, by_z.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert (by_x.status_code, by_x.json()["code"]) == (403, "SEGREGATION_OF_DUTIES"), (
        "Y's earlier check does not make the number X entered checkable by X"
    )
    assert rechecked.status_code == 200, rechecked.text
    assert (nobody_entered.status_code, nobody_entered.json()["code"]) == (409, "CONFLICT")
    assert nobody_entered.json()["reason"] == "registration_not_entered"

    async with session_factory() as session:
        doctor = await session.get(Doctor, chain.rao)
        assert doctor is not None
        users = {user.username: user.id for user in await session.scalars(select(StaffUser))}
        assert (
            doctor.registration_number_entered_by,
            doctor.hpr_id_entered_by,
            doctor.registration_council_entered_by,
            doctor.registration_checked_by,
        ) == (users["xavier"], users["xavier"], users["zubin"], users["yamini"]), "a check clears no enterer"
        with pytest.raises(IntegrityError, match="ck_doctors_registration_checker"):
            await session.execute(
                update(Doctor)
                .where(Doctor.id == chain.rao)
                .values(registration_number_entered_by=users["yamini"])
            )


async def test_publish_needs_someone_who_did_not_edit_since_the_last_publish(
    settings: Settings, session_factory: Factory
) -> None:
    """Security review: every editor since the last publish is kept, a save that changes nothing adds nobody,
    and the Phase 1 admin edit of the name or specialty sends a published profile back to draft."""
    chain = await build_chain(session_factory, patients=0)
    for name in ("anita", "bharat", "chitra"):
        await add_staff(session_factory, name, "admin")
    await name_entered(session_factory, chain.rao, "anita")
    url = f"/api/v1/doctors/{chain.rao}"
    register = {"public_register": "NMC Indian Medical Register"}

    async with api_client(settings, session_factory, clock=lambda: NOW) as a:
        a_csrf = await login(a, "anita")
        start = await a.get(f"{url}/profile")
        by_a = await a.patch(
            f"{url}/profile", json=COMPLETE, headers={**a_csrf, "If-Match": start.headers["ETag"]}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as b:
        b_csrf = await login(b, "bharat")
        by_b = await b.patch(
            f"{url}/profile",
            json={"qualifications": "MBBS, MS (Ortho)"},
            headers={**b_csrf, "If-Match": by_a.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as a:
        a_publish = await a.post(
            f"{url}/profile/publish", headers={**await login(a, "anita"), "If-Match": by_b.headers["ETag"]}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as c:
        c_csrf = await login(c, "chitra")
        unchanged = await c.patch(
            f"{url}/profile",
            json={"qualifications": "MBBS, MS (Ortho)", "languages": COMPLETE["languages"]},
            headers={**c_csrf, "If-Match": by_b.headers["ETag"]},
        )
        published = await c.post(
            f"{url}/profile/publish", headers={**c_csrf, "If-Match": by_b.headers["ETag"]}
        )
        checked = await c.post(
            f"{url}/registration-check",
            json=register,
            headers={**c_csrf, "If-Match": published.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as a:
        a_csrf = await login(a, "anita")
        renamed = await a.patch(url, json={"name": "Dr. Kavya Rao Iyer"}, headers=a_csrf)
        after_rename = await a.get(f"{url}/profile")
        a_again = await a.post(
            f"{url}/profile/publish", headers={**a_csrf, "If-Match": after_rename.headers["ETag"]}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as b:
        b_csrf = await login(b, "bharat")
        republished = await b.post(
            f"{url}/profile/publish", headers={**b_csrf, "If-Match": after_rename.headers["ETag"]}
        )
        rechecked = await b.post(
            f"{url}/registration-check",
            json=register,
            headers={**b_csrf, "If-Match": republished.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as c:
        respecialised = await c.patch(
            url, json={"specialty": "Orthopaedic surgery"}, headers=await login(c, "chitra")
        )
        after_specialty = await c.get(f"{url}/profile")
    async with api_client(settings, session_factory, clock=lambda: NOW) as b:
        by_checker = await b.patch(
            url, json={"specialty": "Orthopaedics and trauma"}, headers=await login(b, "bharat")
        )
        after_checker = await b.get(f"{url}/profile")

    assert by_a.status_code == by_b.status_code == 200, (by_a.text, by_b.text)
    assert (a_publish.status_code, a_publish.json()["code"]) == (403, "SEGREGATION_OF_DUTIES"), (
        "A edited before B: not being the last editor is not enough"
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.headers["ETag"] == by_b.headers["ETag"], "a save that changes nothing is no edit"
    assert unchanged.json()["edited_by_you"] is False
    assert published.status_code == 200, published.text
    assert checked.status_code == 200, checked.text
    assert renamed.status_code == 200, renamed.text
    assert (after_rename.json()["status"], after_rename.json()["registration_checked"]) == ("draft", False), (
        "the admin rename leaves the patient pages until published again, and the badge no longer applies"
    )
    assert after_rename.json()["version"] > checked.json()["version"]
    assert (a_again.status_code, a_again.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert republished.status_code == 200, "B's edits were approved by C's publish"
    assert rechecked.status_code == 200, rechecked.text
    assert respecialised.status_code == 200, respecialised.text
    assert (after_specialty.json()["status"], after_specialty.json()["registration_checked"]) == (
        "draft",
        True,
    ), "a specialty change needs a publish, not a new registration check"
    assert by_checker.status_code == 200, by_checker.text
    assert after_checker.json()["registration_checked"] is False, (
        "the checker's own edit ends the check: the checker and the last editor are never one person"
    )

    async with session_factory() as session:
        doctor = await session.get(Doctor, chain.rao)
        assert doctor is not None
        users = {user.username: user.id for user in await session.scalars(select(StaffUser))}
        assert doctor.profile_editors == [users["chitra"], users["bharat"]]
        assert doctor.profile_published_by is None
        await session.execute(
            update(Doctor)
            .where(Doctor.id == chain.rao)
            .values(
                profile_status="published",
                profile_published_by=users["chitra"],
                profile_published_at=NOW,
                profile_editors=[],
            )
        )
        with pytest.raises(IntegrityError, match="ck_doctors_publisher_not_editor"):
            await session.execute(
                update(Doctor).where(Doctor.id == chain.rao).values(profile_editors=[users["chitra"]])
            )


async def test_whoever_entered_the_name_does_not_check_the_registration(
    settings: Settings, session_factory: Factory
) -> None:
    """Security review: the check vouches for the name together with the number, so whoever last entered the
    name (creating the doctor or renaming it in the doctor's details) may not check it. Saving an unchanged
    name records nobody, but where no enterer is known (the chain's doctors have no audit rows, like doctors
    that 0036 could not backfill) everyone in the doctor's create and update audit rows is kept out."""
    chain = await build_chain(session_factory, patients=0)
    for name in ("wendy", "victor", "uma", "tara"):
        await add_staff(session_factory, name, "admin")
    register = {"public_register": "NMC Indian Medical Register"}

    async with api_client(settings, session_factory, clock=lambda: NOW) as w:
        w_csrf = await login(w, "wendy")
        created = await w.post(
            "/api/v1/doctors",
            json={"name": "Dr. Meera Nair", "specialty": "Dermatology"},
            headers={**w_csrf, "Idempotency-Key": str(uuid.uuid4())},
        )
    url = f"/api/v1/doctors/{created.json()['id']}"
    async with api_client(settings, session_factory, clock=lambda: NOW) as v:
        v_csrf = await login(v, "victor")
        start = await v.get(f"{url}/profile")
        entered = await v.patch(
            f"{url}/profile", json=COMPLETE, headers={**v_csrf, "If-Match": start.headers["ETag"]}
        )
        legacy_start = await v.get(f"/api/v1/doctors/{chain.rao}/profile")
        legacy = await v.patch(
            f"/api/v1/doctors/{chain.rao}/profile",
            json={**COMPLETE, "registration_number": "KMC-777777", "hpr_id": "71-7777-7777-7777"},
            headers={**v_csrf, "If-Match": legacy_start.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as w:
        w_csrf = await login(w, "wendy")
        seen_by_w = await w.get(f"{url}/profile")
        by_w = await w.post(
            f"{url}/registration-check",
            json=register,
            headers={**w_csrf, "If-Match": entered.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as t:
        t_csrf = await login(t, "tara")
        resaved = await t.patch(
            f"/api/v1/doctors/{chain.rao}", json={"name": "Dr. Kavya Rao"}, headers=t_csrf
        )
        after_resave = await t.get(f"/api/v1/doctors/{chain.rao}/profile")
        by_t = await t.post(
            f"/api/v1/doctors/{chain.rao}/registration-check",
            json=register,
            headers={**t_csrf, "If-Match": after_resave.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as w:
        legacy_by_w = await w.post(
            f"/api/v1/doctors/{chain.rao}/registration-check",
            json=register,
            headers={**await login(w, "wendy"), "If-Match": after_resave.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as u:
        u_csrf = await login(u, "uma")
        by_u = await u.post(
            f"{url}/registration-check",
            json=register,
            headers={**u_csrf, "If-Match": entered.headers["ETag"]},
        )
        renamed = await u.patch(url, json={"name": "Dr. Meera Nair Menon"}, headers=u_csrf)
        after_rename = await u.get(f"{url}/profile")
        own_rename = await u.post(
            f"{url}/registration-check",
            json=register,
            headers={**u_csrf, "If-Match": after_rename.headers["ETag"]},
        )

    assert created.status_code == 201, created.text
    assert entered.status_code == legacy.status_code == 200, (entered.text, legacy.text)
    assert seen_by_w.json()["registration_entered_by_you"] is True, "W typed the name"
    assert (by_w.status_code, by_w.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert resaved.status_code == 200, resaved.text
    assert after_resave.headers["ETag"] == legacy.headers["ETag"], "an unchanged name changes no profile"
    assert after_resave.json()["registration_entered_by_you"] is True, (
        "T sent the name in the doctor's details"
    )
    assert (by_t.status_code, by_t.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert legacy_by_w.status_code == 200, legacy_by_w.text
    assert by_u.status_code == 200, by_u.text
    assert renamed.status_code == 200, renamed.text
    assert after_rename.json()["registration_checked"] is False, "a new name needs a new check"
    assert (own_rename.status_code, own_rename.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")

    async with session_factory() as session:
        users = {user.username: user.id for user in await session.scalars(select(StaffUser))}
        renamed_doctor = await session.get(Doctor, uuid.UUID(created.json()["id"]))
        legacy_doctor = await session.get(Doctor, chain.rao)
        assert renamed_doctor is not None
        assert legacy_doctor is not None
        assert renamed_doctor.name_entered_by == users["uma"]
        assert (legacy_doctor.name_entered_by, legacy_doctor.registration_checked_by) == (
            None,
            users["wendy"],
        ), "a save of the unchanged name makes nobody its enterer"
        with pytest.raises(IntegrityError, match="ck_doctors_registration_checker"):
            await session.execute(
                update(Doctor).where(Doctor.id == chain.rao).values(name_entered_by=users["wendy"])
            )


async def test_hidden_characters_are_refused_in_profile_text(
    settings: Settings, session_factory: Factory
) -> None:
    """Security review: a blank Hangul filler looks like a space but folds to none, so the claims check would
    miss "best cardiologist"; profile and doctor text with hidden characters is refused at input. Hindi keeps
    ZWJ and ZWNJ between Devanagari characters."""
    chain = await build_chain(session_factory, patients=0)
    await add_staff(session_factory, "boss", "admin")
    url = f"/api/v1/doctors/{chain.rao}"
    hindi = "हड्\N{ZERO WIDTH JOINER}डी रोग विशेषज्ञ"
    async with api_client(settings, session_factory, clock=lambda: NOW) as boss:
        csrf = await login(boss, "boss")
        start = await boss.get(f"{url}/profile")
        filler = await boss.patch(
            f"{url}/profile",
            json={"qualifications": "best\N{HANGUL FILLER}cardiologist"},
            headers={**csrf, "If-Match": start.headers["ETag"]},
        )
        renamed = await boss.patch(url, json={"name": "Dr.\N{ZERO WIDTH SPACE} Kavya Rao"}, headers=csrf)
        saved = await boss.patch(
            f"{url}/profile",
            json={"qualifications": hindi},
            headers={**csrf, "If-Match": start.headers["ETag"]},
        )

    assert filler.status_code == renamed.status_code == 422, (filler.text, renamed.text)
    assert [(e["pointer"], e["code"], e["message"]) for e in filler.json()["errors"]] == [
        ("/qualifications", "hidden_characters", "Remove the hidden characters from this text.")
    ]
    assert [(e["pointer"], e["code"]) for e in renamed.json()["errors"]] == [("/name", "hidden_characters")]
    assert saved.status_code == 200, saved.text
    assert saved.json()["qualifications"] == hindi
