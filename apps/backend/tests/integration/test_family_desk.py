"""The family at the front desk through the real staff API and database: search by mobile through the blind
index (E06-S09-AC1) and the holder's consent to a member added at the counter, by a code to the holder's
number or recorded aloud (E06-S09-AC2). Every desk read of a family is audited."""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings

from .api_harness import login
from .factories import fictional_phone
from .family_harness import FAMILY, Clinic, open_clinic, outside, years_ago

SEARCH = "/api/v1/persons/search"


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


async def test_the_desk_finds_a_family_by_mobile_and_adds_a_member_with_the_holders_consent(
    clinic: Clinic,
) -> None:
    number = fictional_phone()
    csrf = await clinic.sign_in(number)
    today = date.fromisoformat((await outside(clinic.phone.get(FAMILY))).json()["today"])
    adult = clinic.notices["consent_text"]
    for name, relationship, years in (("Asha Verma", "self", 40), ("Rohan Verma", "child", 10)):
        notice = adult if years >= 18 else clinic.notices["guardian_consent"]
        added = await clinic.add(
            csrf, full_name=name, date_of_birth=years_ago(today, years), sex="female",
            relationship=relationship, notice_version_id=notice,
        )  # fmt: skip
        assert added.status_code == 201, added.text
    desk = await login(clinic.desk, "desk")

    # E06-S09-AC1: the number in the body, matched by its blind index; each member with relationship and
    # date of birth.
    found = await outside(clinic.desk.post(SEARCH, json={"mobile": number}, headers=desk))
    assert found.status_code == 200, found.text
    [family] = found.json()["families"]
    assert family["phone_last4"] == number[-4:]
    rows = {(m["full_name"], m["relationship"], m["date_of_birth"]) for m in family["members"]}
    assert rows == {
        ("Asha Verma", "self", years_ago(today, 40)),
        ("Rohan Verma", "child", years_ago(today, 10)),
    }
    assert found.json()["unlinked"] == []
    nobody = await outside(clinic.desk.post(SEARCH, json={"mobile": fictional_phone()}, headers=desk))
    assert nobody.json() == {"families": [], "unlinked": [], "records_not_shared": False}
    invalid = await outside(clinic.desk.post(SEARCH, json={"mobile": "12345"}, headers=desk))
    assert (invalid.status_code, invalid.json()["errors"][0]["code"]) == (422, "invalid_mobile")
    assert "12345" not in invalid.text

    holder = family["account_holder_id"]
    persons = f"/api/v1/account-holders/{holder}/persons"
    listed = await outside(clinic.desk.get(persons))
    assert listed.status_code == 200, listed.text
    missing = await outside(clinic.desk.get(f"/api/v1/account-holders/{uuid.uuid7()}/persons"))
    assert missing.status_code == 404
    member = {
        "full_name": "Kamla Devi",
        "date_of_birth": "1956-01-12",
        "sex": "female",
        "relationship": "parent",
        "notice_version_id": adult,
    }

    # E06-S09-AC2, verbal: the checkbox is required, and the staff member is on the consent row.
    unticked = await outside(
        clinic.desk.post(
            persons, json={**member, "consent_method": "verbal"}, headers={**desk, **clinic.key()}
        )
    )
    assert unticked.status_code == 422, unticked.text

    # E06-S09-AC2, by code: the code goes to the holder's own number, and only that holder's code counts.
    sent = await outside(clinic.desk.post(f"/api/v1/account-holders/{holder}/consent-codes", headers=desk))
    assert sent.status_code == 201, sent.text
    assert (clinic.sender.sent[-1].destination, clinic.sender.sent[-1].purpose) == (number, "family_consent")
    assert sent.json()["destination_last4"] == number[-4:]
    by_code = {**member, "consent_method": "otp", "challenge_id": sent.json()["challenge_id"]}
    wrong = await outside(
        clinic.desk.post(persons, json={**by_code, "code": "000000" if clinic.sender.last_code() != "000000"
                                        else "111111"}, headers={**desk, **clinic.key()})
    )  # fmt: skip
    assert (wrong.status_code, wrong.json()["code"]) == (400, "OTP_INVALID")
    key = clinic.key()
    right = await outside(
        clinic.desk.post(
            persons, json={**by_code, "code": clinic.sender.last_code()}, headers={**desk, **key}
        )
    )
    assert right.status_code == 201, right.text
    replayed = await outside(
        clinic.desk.post(
            persons, json={**by_code, "code": clinic.sender.last_code()}, headers={**desk, **key}
        )
    )
    assert (replayed.status_code, replayed.headers["Idempotent-Replayed"]) == (201, "true")
    [consent] = await clinic.rows(
        "select actor_kind, channel, actor_id is not null as by_staff, evidence_ref from consent_records "
        "where patient_id = :p",
        p=right.json()["person_id"],
    )
    assert tuple(consent)[:3] == ("account_holder", "desk", True)
    assert consent.evidence_ref.startswith("otp:")

    aloud = await outside(
        clinic.desk.post(
            persons,
            json={**member, "full_name": "Ramesh Verma", "relationship": "spouse", "consent_method": "verbal",
                  "verbal_consent_recorded": True},
            headers={**desk, **clinic.key()},
        )
    )  # fmt: skip
    assert aloud.status_code == 201, aloud.text
    [heard] = await clinic.rows(
        "select actor_kind, evidence_ref from consent_records where patient_id = :p",
        p=aloud.json()["person_id"],
    )
    assert heard.actor_kind == "staff_verbal"
    assert heard.evidence_ref.startswith("verbal:")

    audit = await clinic.rows(
        "select action, args_json::text as args from audit_log "
        "where action in ('patients.searched', 'family.viewed') order by id"
    )
    assert [row.action for row in audit] == ["patients.searched", "patients.searched", "family.viewed"]
    assert all(number[1:] not in row.args for row in audit), "no number in an audit row"
