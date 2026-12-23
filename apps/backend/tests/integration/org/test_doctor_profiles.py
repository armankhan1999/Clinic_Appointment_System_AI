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
from clinic.db.models import AuditLog, Doctor, OutboxEvent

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


async def test_publish_needs_a_second_person_and_the_badge_a_recorded_check(
    settings: Settings, session_factory: Factory, migrator_engine: AsyncEngine
) -> None:
    chain = await build_chain(session_factory, patients=0)
    await add_staff(session_factory, "boss", "admin")
    await add_staff(session_factory, "second", "admin")
    await add_staff(session_factory, "desk", "receptionist")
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


async def test_the_number_is_checked_by_someone_who_neither_entered_it_nor_last_edited(
    settings: Settings, session_factory: Factory
) -> None:
    """Security review: whoever entered a stored registration value may not check it, also after someone else
    changes another registration field; a number nobody is recorded as entering is not checked at all."""
    chain = await build_chain(session_factory, patients=0)
    for name in ("enterer", "editor", "checker"):
        await add_staff(session_factory, name, "admin")
    async with session_factory() as session:
        await session.execute(
            update(Doctor)
            .where(Doctor.id == chain.mehta)
            .values(registration_number="KMC-1", version=Doctor.version + 1)
        )
        await session.commit()
    url = f"/api/v1/doctors/{chain.rao}"
    register = {"public_register": "NMC Indian Medical Register"}

    async with api_client(settings, session_factory, clock=lambda: NOW) as enterer:
        csrf = await login(enterer, "enterer")
        start = await enterer.get(f"{url}/profile")
        entered = await enterer.patch(
            f"{url}/profile", json=COMPLETE, headers={**csrf, "If-Match": start.headers["ETag"]}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as editor:
        csrf = await login(editor, "editor")
        edited = await editor.patch(
            f"{url}/profile",
            json={"registration_council": "National Medical Commission"},
            headers={**csrf, "If-Match": entered.headers["ETag"]},
        )
        by_editor = await editor.post(
            f"{url}/registration-check", json=register, headers={**csrf, "If-Match": edited.headers["ETag"]}
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as enterer:
        by_enterer = await enterer.post(
            f"{url}/registration-check",
            json=register,
            headers={**await login(enterer, "enterer"), "If-Match": edited.headers["ETag"]},
        )
    async with api_client(settings, session_factory, clock=lambda: NOW) as checker:
        csrf = await login(checker, "checker")
        unseen = await checker.post(
            f"{url}/registration-check", json=register, headers={**csrf, "If-Match": entered.headers["ETag"]}
        )
        by_checker = await checker.post(
            f"{url}/registration-check", json=register, headers={**csrf, "If-Match": edited.headers["ETag"]}
        )
        legacy = await checker.get(f"/api/v1/doctors/{chain.mehta}/profile")
        nobody_entered = await checker.post(
            f"/api/v1/doctors/{chain.mehta}/registration-check",
            json=register,
            headers={**csrf, "If-Match": legacy.headers["ETag"]},
        )

    assert entered.status_code == edited.status_code == 200, (entered.text, edited.text)
    assert (by_editor.status_code, by_editor.json()["code"]) == (403, "SEGREGATION_OF_DUTIES")
    assert (by_enterer.status_code, by_enterer.json()["code"]) == (403, "SEGREGATION_OF_DUTIES"), (
        "the person who typed the number cannot check it after someone else's edit"
    )
    assert (unseen.status_code, unseen.json()["code"]) == (412, "PRECONDITION_FAILED")
    assert by_checker.status_code == 200, by_checker.text
    assert by_checker.json()["registration_checked"] is True
    assert (nobody_entered.status_code, nobody_entered.json()["code"]) == (409, "CONFLICT")
    assert nobody_entered.json()["reason"] == "registration_not_entered"

    async with session_factory() as session:
        doctor = await session.get(Doctor, chain.rao)
        assert doctor is not None
        assert doctor.registration_enterers == [], "a recorded check empties the list"
        with pytest.raises(IntegrityError, match="ck_doctors_registration_checker"):
            await session.execute(
                update(Doctor)
                .where(Doctor.id == chain.rao)
                .values(registration_enterers=[doctor.registration_checked_by])
            )
