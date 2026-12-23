"""Correcting and removing a family member through the patient and staff APIs on the real database (E06-S08
AC1 to AC5; backend LLD 7.3 PATCH /persons/{person_id}, DELETE /family-links/{link_id},
/patient-change-requests; 7.4 PATCH /family/{person_id}, DELETE /family/{link_id})."""

from collections.abc import AsyncIterator
from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.db.models import Patient
from clinic.patients.app.family_edits import DESK_CORRECTED, LINK_ENDED
from clinic.shared.tenancy import TENANT_1_ID, TENANT_1_MAIN_BRANCH_ID

from .api_harness import login
from .factories import add_main_branch, fictional_phone, future_slot, make_appointment, make_doctor
from .family_harness import FAMILY, Clinic, open_clinic, outside, years_ago
from .test_tenant_foundation import schema_tx

QUEUE = "/api/v1/patient-change-requests"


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


async def family_of_three(
    clinic: Clinic, number: str
) -> tuple[dict[str, str], date, dict[str, dict[str, str]]]:
    """A signed-in caregiver with themself, a son and a mother; answers the write headers, the hospital's
    date and the members by name."""
    csrf = await clinic.sign_in(number)
    today = date.fromisoformat((await outside(clinic.phone.get(FAMILY))).json()["today"])
    for name, relationship, years in (("Asha Verma", "self", 40), ("Rohan Verma", "child", 10),
                                      ("Kamla Devi", "parent", 68)):  # fmt: skip
        notice = clinic.notices["consent_text" if years >= 18 else "guardian_consent"]
        added = await clinic.add(
            csrf, full_name=name, date_of_birth=years_ago(today, years), sex="female",
            relationship=relationship, notice_version_id=notice,
        )  # fmt: skip
        assert added.status_code == 201, added.text
    family = (await outside(clinic.phone.get(FAMILY))).json()
    if not await clinic.rows("select 1 from branches where id = :id", id=TENANT_1_MAIN_BRANCH_ID):
        async with schema_tx(clinic.tenants, clinic.settings.db_test_schema, TENANT_1_ID) as conn:
            await add_main_branch(conn, clinic.settings.db_test_schema, TENANT_1_MAIN_BRANCH_ID)
    return csrf, today, {m["full_name"]: m for m in family["members"]}


async def ask_birth_date(clinic: Clinic, csrf: dict[str, str], person_id: str, born: str) -> str:
    """A new date of birth, confirmed by the code sent to the holder; answers the change request id."""
    member = f"{FAMILY}/{person_id}"
    asked = await outside(clinic.phone.patch(member, json={"date_of_birth": born}, headers=csrf))
    code = {"challenge_id": asked.json()["code_sent"]["challenge_id"], "code": clinic.sender.last_code()}
    saved = await outside(clinic.phone.patch(member, json={"date_of_birth": born, **code}, headers=csrf))
    assert saved.status_code == 200, saved.text
    return str(saved.json()["review"]["change_request_id"])


async def test_a_member_leaves_the_number_but_not_while_a_visit_is_ahead(
    clinic: Clinic, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    csrf, _, members = await family_of_three(clinic, fictional_phone())
    rohan, kamla, asha = members["Rohan Verma"], members["Kamla Devi"], members["Asha Verma"]
    async with session_factory() as session:
        doctor = await make_doctor(session, name="Dr. Meera Iyer")
        person = await session.get(Patient, rohan["person_id"])
        assert person is not None
        visit = await make_appointment(session, doctor=doctor, patient=person, start=future_slot())
        await session.commit()
        visit_id, visit_ref = str(visit.id), visit.ref

    # AC2: refused while a visit is ahead, and the refusal names it.
    kept = await outside(clinic.phone.delete(f"{FAMILY}/{rohan['link_id']}", headers=csrf))
    assert (kept.status_code, kept.json()["code"], kept.json()["reason"]) == (409, "CONFLICT", "visit_ahead")
    assert (kept.json()["appointment_id"], kept.json()["appointment_ref"]) == (visit_id, visit_ref)
    assert kept.json()["doctor_name"] == "Dr. Meera Iyer"

    # AC1: the link ends with a timestamp, the person record stays, the member leaves the picker.
    waiting = await ask_birth_date(clinic, csrf, kamla["person_id"], "1956-01-01")
    gone = await outside(clinic.phone.delete(f"{FAMILY}/{kamla['link_id']}", headers=csrf))
    assert gone.status_code == 204, gone.text
    again = await outside(clinic.phone.delete(f"{FAMILY}/{kamla['link_id']}", headers=csrf))
    assert again.status_code == 204, "removing an ended link again changes nothing"
    [link] = await clinic.rows(
        "select l.status, l.revoked_at is not null as ended, p.deleted_at is null as kept "
        "from family_links l join patients p on p.id = l.patient_id where l.id = :id",
        id=kamla["link_id"],
    )
    assert tuple(link) == ("revoked", True, True)
    [closed] = await clinic.rows(
        "select status, reason from patient_change_requests where id = :id", id=waiting
    )
    assert tuple(closed) == ("rejected", LINK_ENDED), "security review: an unlinked holder's request closes"
    listed = (await outside(clinic.phone.get(FAMILY))).json()["members"]
    assert {m["full_name"] for m in listed} == {"Asha Verma", "Rohan Verma"}
    self_link = await outside(clinic.phone.delete(f"{FAMILY}/{asha['link_id']}", headers=csrf))
    assert (self_link.status_code, self_link.json()["reason"]) == (409, "self_link")

    # Another number's link is 404 and recorded as an attempt.
    stranger = await clinic.sign_in(fictional_phone())
    foreign = await outside(clinic.phone.delete(f"{FAMILY}/{rohan['link_id']}", headers=stranger))
    assert foreign.status_code == 404
    idor = await clinic.rows("select entity_id from audit_log where action = 'security.idor_attempt'")
    assert [r.entity_id for r in idor] == [rohan["link_id"]]

    # The desk: a Front-desk executive may not unlink (REG and BA only); a branch admin may, by the same rule.
    desk = await login(clinic.desk, "desk")
    refused = await outside(clinic.desk.delete(f"/api/v1/family-links/{rohan['link_id']}", headers=desk))
    assert refused.status_code == 403
    assert (await outside(clinic.desk.get(QUEUE))).json()["items"] == [], "nothing of an ended link waits"
    admin = await login(clinic.admin, "admin")
    blocked = await outside(clinic.admin.delete(f"/api/v1/family-links/{rohan['link_id']}", headers=admin))
    assert (blocked.status_code, blocked.json()["reason"]) == (409, "visit_ahead")

    # AC5: each removal is audited with hashes, and no number in the row.
    audit = await clinic.rows(
        "select entity_id, before_hash is not null as b, after_hash is not null as a, "
        "args_json::text as args from audit_log where action = 'family.member_updated' order by id"
    )
    assert [(r.entity_id, r.b, r.a) for r in audit] == [(kamla["link_id"], True, True)] * 2
    assert f'"closed_change_requests": ["{waiting}"]' in audit[1].args


async def test_a_new_date_of_birth_needs_the_holders_code_and_the_front_desks_approval(
    clinic: Clinic,
) -> None:
    number = fictional_phone()
    csrf, _, members = await family_of_three(clinic, number)
    kamla = members["Kamla Devi"]
    old_birth = kamla["date_of_birth"]
    new_birth = (date.fromisoformat(old_birth) - timedelta(days=400)).isoformat()
    member = f"{FAMILY}/{kamla['person_id']}"

    # The name changes at once; the date of birth sends a code to the holder's own number and changes nothing.
    asked = await outside(
        clinic.phone.patch(
            member, json={"full_name": "Kamla Devi Verma", "date_of_birth": new_birth}, headers=csrf
        )
    )
    assert asked.status_code == 200, asked.text
    assert asked.json()["code_sent"]["destination_last4"] == number[-4:]
    assert asked.json()["member"]["full_name"] == "Kamla Devi", "nothing is saved before the code"
    assert (clinic.sender.sent[-1].destination, clinic.sender.sent[-1].purpose) == (number, "family_change")
    assert not await clinic.rows("select 1 from patient_change_requests")
    challenge = asked.json()["code_sent"]["challenge_id"]
    code = clinic.sender.last_code()
    body = {"full_name": "Kamla Devi Verma", "date_of_birth": new_birth, "challenge_id": challenge}

    wrong = await outside(
        clinic.phone.patch(
            member, json={**body, "code": "000000" if code != "000000" else "111111"}, headers=csrf
        )
    )
    assert (wrong.status_code, wrong.json()["code"]) == (400, "OTP_INVALID")
    saved = await outside(clinic.phone.patch(member, json={**body, "code": code}, headers=csrf))
    assert saved.status_code == 200, saved.text
    answer = saved.json()
    assert answer["member"]["full_name"] == "Kamla Devi Verma"
    assert answer["member"]["date_of_birth"] == old_birth, "AC3: the stored date waits for the front desk"
    assert answer["member"]["date_of_birth_waiting"] is True
    assert answer["review"]["date_of_birth"] == new_birth
    request_id = answer["review"]["change_request_id"]

    # The queue: Front-desk executives decide; a branch admin may not; a stale version is 412.
    admin = await login(clinic.admin, "admin")
    assert (await outside(clinic.admin.get(QUEUE))).status_code == 403
    desk = await login(clinic.desk, "desk")
    queue = await outside(clinic.desk.get(QUEUE))
    assert queue.status_code == 200, queue.text
    [item] = queue.json()["items"]
    assert (item["change_request_id"], item["old_value"], item["requested_value"]) == (
        request_id,
        old_birth,
        new_birth,
    )
    assert item["holder_phone_last4"] == number[-4:]
    approve = f"{QUEUE}/{request_id}/approve"
    stale = await outside(clinic.desk.post(approve, headers={**desk, "If-Match": '"99"'}))
    assert stale.status_code == 412
    approved = await outside(
        clinic.desk.post(approve, headers={**desk, "If-Match": queue.json()["etags"][request_id]})
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    twice = await outside(clinic.desk.post(approve, headers={**desk, "If-Match": approved.headers["ETag"]}))
    assert (twice.status_code, twice.json()["reason"]) == (409, "already_decided")
    listed = {m["full_name"]: m for m in (await outside(clinic.phone.get(FAMILY))).json()["members"]}
    assert listed["Kamla Devi Verma"]["date_of_birth"] == new_birth
    assert listed["Kamla Devi Verma"]["date_of_birth_waiting"] is False

    # The desk corrects a person directly, against the version it read; a branch admin may not.
    person = f"/api/v1/persons/{kamla['person_id']}"
    read = await outside(clinic.desk.get(person))
    fixed = await outside(
        clinic.desk.patch(person, json={"sex": "other"}, headers={**desk, "If-Match": read.headers["ETag"]})
    )
    assert (fixed.status_code, fixed.json()["sex"]) == (200, "other"), fixed.text
    late = await outside(
        clinic.desk.patch(person, json={"sex": "female"}, headers={**desk, "If-Match": read.headers["ETag"]})
    )
    assert late.status_code == 412
    not_theirs = await outside(
        clinic.admin.patch(
            person, json={"sex": "female"}, headers={**admin, "If-Match": fixed.headers["ETag"]}
        )
    )
    assert not_theirs.status_code == 403

    # AC5: hashes of before and after, the decision, and no number, code or date in the row.
    audit = await clinic.rows(
        "select entity_type, before_hash is not null and after_hash is not null as hashed, "
        "args_json::text as args from audit_log where action = 'family.member_updated' order by id"
    )
    assert [(r.entity_type, r.hashed) for r in audit] == [
        ("family_link", True),
        ("patient", True),
        ("patient", True),
    ]
    assert '"decision": "approved"' in audit[1].args
    told = await clinic.rows(
        "select kind, patient_id::text as person from notifications where kind = 'family_update'"
    )
    assert [(r.kind, r.person) for r in told] == [("family_update", kamla["person_id"])], (
        "AC3: the holder is told the decision once, a repeated approve tells nobody"
    )
    for row in audit:
        assert number[1:] not in row.args
        assert code not in row.args
        assert new_birth not in row.args
    events = await clinic.rows(
        "select payload ->> 'source' as source from outbox_events where event_type = 'person.updated' "
        "order by id"
    )
    assert [e.source for e in events] == ["patient_web", "change_request", "desk"]

    # Security review: approval re-checks the stored date, and a desk correction closes what waits on it.
    later = (date.fromisoformat(new_birth) - timedelta(days=30)).isoformat()
    second = await ask_birth_date(clinic, csrf, kamla["person_id"], later)
    [moved] = await clinic.rows(  # changed outside this flow, as a hospital system could
        "update patients set date_of_birth = date_of_birth - 1 where id = :id returning date_of_birth",
        id=kamla["person_id"],
    )
    queue = await outside(clinic.desk.get(QUEUE))
    [item] = queue.json()["items"]
    assert (item["old_value"], item["current_value"]) == (new_birth, moved.date_of_birth.isoformat())
    outdated = await outside(
        clinic.desk.post(
            f"{QUEUE}/{second}/approve", headers={**desk, "If-Match": queue.json()["etags"][second]}
        )
    )
    assert (outdated.status_code, outdated.json()["reason"]) == (409, "record_changed")
    current = await outside(clinic.desk.get(person))
    corrected = await outside(
        clinic.desk.patch(
            person, json={"date_of_birth": later}, headers={**desk, "If-Match": current.headers["ETag"]}
        )
    )
    assert corrected.status_code == 200, corrected.text
    [closed] = await clinic.rows(
        "select status, reason from patient_change_requests where id = :id", id=second
    )
    assert tuple(closed) == ("rejected", DESK_CORRECTED)
    assert (await outside(clinic.desk.get(QUEUE))).json()["items"] == []


async def test_nothing_changes_when_neither_channel_sends_the_code(clinic: Clinic) -> None:
    """AC4: the sends fail, so nothing is recorded and the caregiver is told to retry or ask the desk."""
    csrf, _, members = await family_of_three(clinic, fictional_phone())
    rohan = members["Rohan Verma"]
    clinic.sender.delivers_on = None
    failed = await outside(
        clinic.phone.patch(
            f"{FAMILY}/{rohan['person_id']}",
            json={
                "full_name": "Rohan K Verma",
                "date_of_birth": (date.fromisoformat(rohan["date_of_birth"]) - timedelta(days=1)).isoformat(),
            },
            headers=csrf,
        )
    )
    assert failed.status_code == 503, failed.text
    assert "try again in a few minutes" in failed.json()["detail"]
    assert not await clinic.rows("select 1 from patient_change_requests")
    [name] = await clinic.rows("select full_name from patients where id = :id", id=rohan["person_id"])
    assert name.full_name == "Rohan Verma"


async def test_a_holder_whose_link_ended_is_not_told_the_desks_decision(clinic: Clinic) -> None:
    """Security review: the decision notice goes only to a holder still linked to the person."""
    csrf, today, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    waiting = await ask_birth_date(clinic, csrf, kamla["person_id"], years_ago(today, 67))
    desk = await login(clinic.desk, "desk")
    etag = (await outside(clinic.desk.get(QUEUE))).json()["etags"][waiting]
    # Ended by a path that left the request open, as a claim did before the security review.
    await clinic.rows(
        "update family_links set status = 'revoked', revoked_at = now() where id = :id returning id",
        id=kamla["link_id"],
    )
    rejected = await outside(
        clinic.desk.post(
            f"{QUEUE}/{waiting}/reject",
            json={"reason": "Not our patient."},
            headers={**desk, "If-Match": etag},
        )
    )
    assert rejected.status_code == 200, rejected.text
    assert not await clinic.rows("select 1 from notifications where kind = 'family_update'")
