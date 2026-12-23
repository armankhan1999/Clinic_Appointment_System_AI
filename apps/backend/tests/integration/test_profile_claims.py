"""An adult dependant claims their own profile through the real patient API and database (E06-S06-AC1 to
AC3, AC5): a wrong detail says nothing about which one, the third refuses the claim, under 18 is 422, and a
claim moves the person to the claimant's number and ends the caregiver's link. The security review's checks:
attempts at one code take turns, a stale consent text is refused before any record is read, a blocked
number and another record group never claim, and a claim closes the caregiver's waiting requests."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings

from .factories import fictional_phone
from .family_harness import FAMILY, Clinic, open_clinic, outside, years_ago
from .test_family_edit import ask_birth_date, family_of_three

CLAIMS = "/api/patient/v1/family/claims"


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


async def test_an_adult_dependant_claims_their_profile_and_wrong_details_say_nothing(clinic: Clinic) -> None:
    csrf = await clinic.sign_in(fictional_phone())
    today = date.fromisoformat((await outside(clinic.phone.get(FAMILY))).json()["today"])
    adult, guardian = clinic.notices["consent_text"], clinic.notices["guardian_consent"]
    born, young = years_ago(today, 19), years_ago(today, 17)
    for name, dob, notice in (("Rohan Verma", born, adult), ("Meera Verma", young, guardian)):
        added = await clinic.add(
            csrf,
            full_name=name,
            date_of_birth=dob,
            sex="male",
            relationship="child",
            notice_version_id=notice,
        )
        assert added.status_code == 201, added.text
    [rohan] = await clinic.rows("SELECT id FROM patients WHERE full_name = 'Rohan Verma'")
    own_number = fictional_phone()

    async with clinic.another_phone() as phone:

        async def verify(claim_id: str, **details: object) -> tuple[int, dict[str, Any]]:
            body = {"phone": own_number, "code": clinic.sender.last_code(), "notice_version_id": adult}
            answer = await outside(phone.post(f"{CLAIMS}/{claim_id}/verify", json={**body, **details}))
            return answer.status_code, answer.json()

        started = await outside(phone.post(CLAIMS, json={"phone": own_number}))
        assert started.status_code == 201, started.text
        claim = started.json()["challenge"]["challenge_id"]
        # The consent text the claimant agrees to by claiming comes with the code.
        assert started.json()["consent_text"]["notice_version_id"] == adult

        # AC3: under 18 by the date given, before anything is looked up.
        status, problem = await verify(claim, full_name="Meera Verma", date_of_birth=young)
        assert (status, problem["code"]) == (422, "CLAIM_AGE_RESTRICTED")
        # AC2: a wrong name and a wrong date get one answer, which names no field.
        wrong_name = await verify(claim, full_name="Rohan Varma", date_of_birth=born)
        wrong_day = await verify(claim, full_name="Rohan Verma", date_of_birth=years_ago(today, 19, 1))
        for status, problem in (wrong_name, wrong_day):
            assert (status, problem["code"]) == (422, "VALIDATION_ERROR")
            assert problem["errors"] == [
                {"pointer": "", "code": "claim_not_matched", "message": problem["errors"][0]["message"]}
            ]
        # AC1: the right details; the code is still usable, as wrong attempts are undone.
        status, claimed = await verify(
            claim, full_name="  rohan   VERMA ", date_of_birth=born, caregiver_reminders=True
        )
        assert status == 200, claimed
        assert claimed == {"person_id": str(rohan.id)}

        # The code is used up: a replay claims nothing twice.
        status, problem = await verify(claim, full_name="Rohan Verma", date_of_birth=born)
        assert (status, problem["code"]) == (400, "OTP_EXPIRED")

        # Another number: the third wrong attempt refuses the claim and uses its code up.
        stranger = fictional_phone()
        again = (await outside(phone.post(CLAIMS, json={"phone": stranger}))).json()["challenge"][
            "challenge_id"
        ]
        body = {"phone": stranger, "code": clinic.sender.last_code(), "notice_version_id": adult}
        body |= {"full_name": "Nobody Known", "date_of_birth": born}
        codes = []
        for _ in range(4):
            answer = await outside(phone.post(f"{CLAIMS}/{again}/verify", json=body))
            errors = answer.json().get("errors") or [{"code": answer.json()["code"]}]
            codes.append((answer.status_code, errors[0]["code"]))
        assert codes == [
            (422, "claim_not_matched"),
            (422, "claim_not_matched"),
            (422, "claim_refused"),
            (400, "OTP_EXPIRED"),
        ]

    links = await clinic.rows(
        "SELECT relationship, status, can_book, receives_reminders, can_view_history FROM family_links "
        "WHERE patient_id = :id ORDER BY relationship",
        id=rohan.id,
    )
    assert [tuple(row) for row in links] == [
        ("child", "revoked", False, True, False),
        ("self", "active", True, True, False),
    ]
    audit = await clinic.rows(
        "SELECT result FROM audit_log WHERE action = 'family.profile_claimed' ORDER BY id"
    )
    assert [row.result for row in audit] == [
        *["CLAIM_NOT_MATCHED"] * 2, "OK", *["CLAIM_NOT_MATCHED"] * 2, "CLAIM_REFUSED"
    ]  # fmt: skip
    [verification] = await clinic.rows(
        "SELECT method, outcome FROM identity_verifications WHERE patient_id = :id", id=rohan.id
    )
    assert tuple(verification) == ("name_dob_match", "passed")
    # AC4: the caregiver's family no longer offers Rohan for new bookings.
    members = (await outside(clinic.phone.get(FAMILY))).json()["members"]
    assert [m["full_name"] for m in members] == ["Meera Verma"]


async def test_claim_attempts_take_turns_and_blocked_or_other_group_claims_fail(clinic: Clinic) -> None:
    csrf, today, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    waiting = await ask_birth_date(clinic, csrf, kamla["person_id"], years_ago(today, 67))
    adult = clinic.notices["consent_text"]

    async with clinic.another_phone() as phone:

        async def start(number: str) -> tuple[str, dict[str, object]]:
            started = await outside(phone.post(CLAIMS, json={"phone": number}))
            assert started.status_code == 201, started.text
            body: dict[str, object] = {"phone": number, "code": clinic.sender.last_code()}
            body |= {
                "notice_version_id": adult,
                "full_name": "Kamla Devi",
                "date_of_birth": kamla["date_of_birth"],
            }
            return str(started.json()["challenge"]["challenge_id"]), body

        async def verify(claim_id: str, body: dict[str, object]) -> tuple[int, str]:
            answer = await outside(phone.post(f"{CLAIMS}/{claim_id}/verify", json=body))
            errors = answer.json().get("errors") or [{"code": answer.json()["code"]}]
            return answer.status_code, str(errors[0]["code"])

        async def untouched(claim_id: str) -> None:
            [challenge] = await clinic.rows(
                "SELECT consumed_at, attempts FROM otp_challenges WHERE id = :id", id=claim_id
            )
            assert tuple(challenge) == (None, 0)

        # A stale consent text is refused before the code or any record is read: no oracle, nothing used.
        claim, body = await start(fictional_phone())
        stale = {**body, "notice_version_id": str(uuid.uuid7())}
        assert await verify(claim, stale) == (422, "consent_changed")
        await untouched(claim)

        # Five wrong attempts at once with the right code: counted one after another, so exactly three.
        answers = await asyncio.gather(
            *(verify(claim, {**body, "full_name": "Kamla Devii"}) for _ in range(5))
        )
        assert sorted(answers) == sorted(
            [(422, "claim_not_matched")] * 2 + [(422, "claim_refused")] + [(400, "OTP_EXPIRED")] * 2
        )
        counted = await clinic.rows(
            "SELECT result FROM audit_log WHERE action = 'family.profile_claimed' AND entity_id = :id",
            id=claim,
        )
        assert sorted(row.result for row in counted) == ["CLAIM_NOT_MATCHED"] * 2 + ["CLAIM_REFUSED"]

        # A blocked number claims nothing, and its code stays as it was.
        blocked = fictional_phone()
        await clinic.sign_in(blocked, phone)
        await clinic.rows(
            "UPDATE account_holders SET status = 'blocked' "
            "WHERE id = (SELECT id FROM account_holders ORDER BY id DESC LIMIT 1) RETURNING id"
        )
        claim, body = await start(blocked)
        assert await verify(claim, body) == (403, "FORBIDDEN")
        await untouched(claim)

        # A person in another record group is never matched from this one.
        await clinic.rows(
            "UPDATE patients SET record_group = 'LE-2' WHERE id = :id RETURNING id", id=kamla["person_id"]
        )
        claim, body = await start(fictional_phone())
        assert await verify(claim, body) == (422, "claim_not_matched")
        await clinic.rows(
            "UPDATE patients SET record_group = 'default' WHERE id = :id RETURNING id", id=kamla["person_id"]
        )

        # The right details: the caregiver's waiting date-of-birth request closes with the claim.
        assert (await verify(claim, body))[0] == 200
    [request] = await clinic.rows(
        "SELECT status, reason FROM patient_change_requests WHERE id = :id", id=waiting
    )
    assert (request.status, request.reason) == (
        "rejected", "The person took over their own profile, so the request was closed."
    )  # fmt: skip
    [claimed] = await clinic.rows(
        "SELECT args_json::text AS args FROM audit_log "
        "WHERE action = 'family.profile_claimed' AND result = 'OK'"
    )
    assert f'"closed_change_requests": ["{waiting}"]' in claimed.args
