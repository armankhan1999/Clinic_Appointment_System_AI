"""An adult dependant claims their own profile through the real patient API and database (E06-S06-AC1 to
AC5; D-92): a wrong detail says nothing about which one, the third refuses the claim and leaves a review item
for the front desk, under 18 is 422, and a match waits out the dispute window before it moves the person to
the claimant's number and ends the caregiver's link. A caregiver's dispute stops it until the desk decides;
the claimant can cancel. The security review's checks: attempts at one code take turns, a stale consent text
is refused before any record is read, a blocked number and another record group never claim, and a completed
claim closes the caregiver's waiting requests."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.channels.app.outbound import Outbound
from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.compliance.infra.consents import SqlConsents
from clinic.config import Settings
from clinic.patients.app.claim_window import ClaimCompletion, ClaimNotices
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.db.unit_of_work import UnitOfWork
from clinic.shared.tenancy import current_tenant

from .api_harness import login
from .factories import fictional_phone
from .family_harness import FAMILY, Clinic, open_clinic, outside, years_ago
from .test_family_edit import ask_birth_date, family_of_three

CLAIMS = "/api/patient/v1/family/claims"
REVIEW = "/api/v1/profile-claims"

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture
async def clinic(
    settings: Settings,
    platform_engine: AsyncEngine,
    migrator_engine: AsyncEngine,
    session_factory: Factory,
    clean_platform: None,
) -> AsyncIterator[Clinic]:
    async with open_clinic(settings, platform_engine, migrator_engine, session_factory) as opened:
        yield opened


async def complete_due(clinic: Clinic, session_factory: Factory, at: datetime) -> int:
    """The job `profile_claims.complete_due`, run at `at` with the app's keys."""
    outbound = Outbound(clinic.crypto, SqlConsents(), ClinicSettingsService(session_factory))
    completion = ClaimCompletion(
        SqlConsents(), SqlAuditWriter(b"k" * 32), clinic.crypto, ClaimNotices(outbound)
    )
    async with UnitOfWork(session_factory, current_tenant()) as uow:
        return await completion.complete_due(uow, at)


async def window_end(clinic: Clinic, claim_id: str) -> datetime:
    [row] = await clinic.rows("SELECT completes_at FROM profile_claims WHERE id = :id", id=claim_id)
    ends: datetime = row.completes_at
    return ends


async def review_queue(clinic: Clinic) -> dict[str, Any]:
    answer = await outside(clinic.desk.get(REVIEW))
    assert answer.status_code == 200, answer.text
    queue: dict[str, Any] = answer.json()
    return queue


async def taken(clinic: Clinic) -> None:
    """A channel took every claim notice. No channel is set up here, so each was skipped; a window nobody in
    the family heard of never completes by itself."""
    await clinic.rows(
        "UPDATE notifications SET status = 'sent', sent_at = now() WHERE kind = 'profile_claim' RETURNING id"
    )


def answer_of(answer: httpx.Response) -> tuple[int, str]:
    payload = answer.json()
    errors = payload.get("errors") or [{"code": payload.get("code", answer.text)}]
    return answer.status_code, str(errors[0]["code"])


async def try_claim(
    clinic: Clinic, phone: httpx.AsyncClient, number: str, name: str, born: str
) -> tuple[str, dict[str, object], httpx.Response]:
    """A new code to `number` and one attempt with these details: the claim id, the body and the answer."""
    started = await outside(phone.post(CLAIMS, json={"phone": number}))
    assert started.status_code == 201, started.text
    claim = str(started.json()["challenge"]["challenge_id"])
    body: dict[str, object] = {"phone": number, "code": clinic.sender.last_code()}
    body |= {"notice_version_id": clinic.notices["consent_text"], "full_name": name, "date_of_birth": born}
    return claim, body, await outside(phone.post(f"{CLAIMS}/{claim}/verify", json=body))


async def claim_row(clinic: Clinic, claim: str) -> tuple[Any, ...]:
    [row] = await clinic.rows(
        "SELECT status, hold_reason, caregiver_notice FROM profile_claims WHERE id = :id", id=claim
    )
    return tuple(row)


async def links_of(clinic: Clinic, person_id: object) -> list[tuple[Any, ...]]:
    rows = await clinic.rows(
        "SELECT relationship, status, can_book, receives_reminders, can_view_history FROM family_links "
        "WHERE patient_id = :id ORDER BY relationship",
        id=person_id,
    )
    return [tuple(row) for row in rows]


async def test_a_claim_waits_out_its_window_and_wrong_details_say_nothing(
    clinic: Clinic, session_factory: Factory
) -> None:
    caregiver = fictional_phone()
    csrf = await clinic.sign_in(caregiver)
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
        # AC1: the right details open the claim; the claimant learns nothing of the record yet.
        status, opened = await verify(
            claim, full_name="  rohan   VERMA ", date_of_birth=born, caregiver_reminders=True
        )
        assert status == 200, opened
        assert (opened["claim_id"], opened["status"], opened["person_id"]) == (claim, "pending", None)

        # The code is used up: a replay opens nothing twice.
        status, problem = await verify(claim, full_name="Rohan Verma", date_of_birth=born)
        assert (status, problem["code"]) == (400, "OTP_EXPIRED")

        # Another number: the third wrong attempt refuses the claim, uses its code up and leaves a review
        # item for the front desk (AC2).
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

    # During the window nothing moves: the caregiver keeps Rohan, the claimant has no link.
    assert await links_of(clinic, rohan.id) == [("child", "active", True, True, False)]
    # Both numbers were told at once, urgently (no channel is set up here, so each notice is skipped).
    notices = await clinic.rows(
        "SELECT count(DISTINCT account_holder_id) AS holders, bool_and(urgency = 'urgent') AS urgent "
        "FROM notifications WHERE kind = 'profile_claim'"
    )
    assert tuple(notices[0]) == (2, True)
    [refused] = await clinic.rows("SELECT status, patient_id FROM profile_claims WHERE id = :id", id=again)
    assert tuple(refused) == ("refused", None)
    desk = await login(clinic.desk, "desk")
    queue = await review_queue(clinic)
    [item] = queue["items"]
    assert (item["claim_id"], item["kind"], item["claimant_last4"]) == (again, "refused", stranger[-4:])
    reviewed = await outside(
        clinic.desk.post(
            f"{REVIEW}/{again}/reject",
            json={"reason": "Called the number; no claim intended."},
            headers={**desk, "If-Match": queue["etags"][again]},
        )
    )
    assert reviewed.status_code == 200, reviewed.text
    assert (await review_queue(clinic))["items"] == []

    # The job: nothing before the window ends, the claim completes after it.
    ends = await window_end(clinic, claim)
    assert ends - datetime.now(ends.tzinfo) > timedelta(hours=47)
    assert await complete_due(clinic, session_factory, ends - timedelta(minutes=1)) == 0
    assert await links_of(clinic, rohan.id) == [("child", "active", True, True, False)]
    await taken(clinic)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 1
    assert await links_of(clinic, rohan.id) == [
        ("child", "revoked", False, True, False),
        ("self", "active", True, True, False),
    ]
    assert await complete_due(clinic, session_factory, ends + timedelta(hours=1)) == 0
    audit = await clinic.rows(
        "SELECT action, result FROM audit_log WHERE action LIKE 'family.profile_claim%' ORDER BY id"
    )
    assert [tuple(row) for row in audit] == [
        *[("family.profile_claimed", "CLAIM_NOT_MATCHED")] * 2,
        ("family.profile_claim_opened", "OK"),
        *[("family.profile_claimed", "CLAIM_NOT_MATCHED")] * 2,
        ("family.profile_claimed", "CLAIM_REFUSED"),
        ("family.profile_claim_decided", "OK"),
        ("family.profile_claimed", "OK"),
    ]
    [verification] = await clinic.rows(
        "SELECT method, outcome FROM identity_verifications WHERE patient_id = :id", id=rohan.id
    )
    assert tuple(verification) == ("name_dob_match", "passed")
    # Both are told the claim completed.
    [told] = await clinic.rows(
        "SELECT count(DISTINCT account_holder_id) AS holders FROM notifications "
        "WHERE kind = 'profile_claim' AND idempotency_key LIKE :key",
        key=f"profile_claim:{claim}:completed:%",
    )
    assert told.holders == 2
    # AC4: the caregiver's family no longer offers Rohan for new bookings.
    members = (await outside(clinic.phone.get(FAMILY))).json()["members"]
    assert [m["full_name"] for m in members] == ["Meera Verma"]


async def test_a_caregivers_dispute_stops_the_claim_until_the_desk_decides(
    clinic: Clinic, session_factory: Factory
) -> None:
    csrf, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    adult = clinic.notices["consent_text"]
    claimant = fictional_phone()

    async with clinic.another_phone() as phone:
        started = await outside(phone.post(CLAIMS, json={"phone": claimant}))
        claim = started.json()["challenge"]["challenge_id"]
        body = {"phone": claimant, "code": clinic.sender.last_code(), "notice_version_id": adult}
        body |= {"full_name": "Kamla Devi", "date_of_birth": kamla["date_of_birth"]}
        opened = await outside(phone.post(f"{CLAIMS}/{claim}/verify", json=body))
        assert opened.status_code == 200, opened.text

        # The caregiver sees the claim on their family's person and disputes it; the claimant cannot.
        listed = (await outside(clinic.phone.get(CLAIMS))).json()["claims"]
        assert [(c["claim_id"], c["role"], c["person_name"]) for c in listed] == [
            (claim, "caregiver", "Kamla Devi")
        ]
        claimant_csrf = await clinic.sign_in(claimant, phone)
        mine = (await outside(phone.get(CLAIMS))).json()["claims"]
        assert [(c["role"], c["person_id"], c["person_name"]) for c in mine] == [("claimant", None, None)]
        stranger = await outside(phone.post(f"{CLAIMS}/{claim}/dispute", headers=claimant_csrf))
        assert stranger.status_code == 404
        disputed = await outside(clinic.phone.post(f"{CLAIMS}/{claim}/dispute", headers=csrf))
        assert (disputed.status_code, disputed.json()["status"]) == (200, "disputed")
        again = await outside(clinic.phone.post(f"{CLAIMS}/{claim}/dispute", headers=csrf))
        assert (again.status_code, again.json()["status"]) == (200, "disputed")

    # A dispute blocks completion at the end of the window.
    ends = await window_end(clinic, claim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 0
    assert ("parent", "active", True, True, False) in await links_of(clinic, kamla["person_id"])

    # The desk rejects it against the version it read; the caregiver keeps everything.
    desk = await login(clinic.desk, "desk")
    queue = await review_queue(clinic)
    [item] = queue["items"]
    assert (item["claim_id"], item["kind"], item["person_name"]) == (claim, "dispute", "Kamla Devi")
    stale = await outside(
        clinic.desk.post(
            f"{REVIEW}/{claim}/reject", json={"reason": "x"}, headers={**desk, "If-Match": '"9"'}
        )
    )
    assert stale.status_code == 412
    rejected = await outside(
        clinic.desk.post(
            f"{REVIEW}/{claim}/reject",
            json={"reason": "The mother called: she did not ask for this."},
            headers={**desk, "If-Match": queue["etags"][claim]},
        )
    )
    assert (rejected.status_code, rejected.json()["status"]) == (200, "rejected")
    assert await links_of(clinic, kamla["person_id"]) == [("parent", "active", True, True, False)]
    [decided] = await clinic.rows(
        "SELECT count(*) AS n FROM audit_log "
        "WHERE action = 'family.profile_claim_decided' AND entity_id = :id",
        id=claim,
    )
    assert decided.n == 1


async def test_claim_attempts_take_turns_and_blocked_or_other_group_claims_fail(
    clinic: Clinic, session_factory: Factory
) -> None:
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
            payload = answer.json()
            errors = payload.get("errors") or [{"code": payload.get("code", answer.text)}]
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

        # The right details open the claim.
        assert (await verify(claim, body))[0] == 200

    # The caregiver's waiting date-of-birth request stays open until the claim completes.
    [request] = await clinic.rows("SELECT status FROM patient_change_requests WHERE id = :id", id=waiting)
    assert request.status == "pending"
    await taken(clinic)
    assert (
        await complete_due(clinic, session_factory, await window_end(clinic, claim) + timedelta(seconds=1))
        == 1
    )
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


async def test_a_window_no_caregiver_heard_of_waits_for_the_desk(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review 1: every caregiver notice was skipped, so nobody could object in the window. The job
    holds the claim for the desk instead of completing it; the desk can still uphold it."""
    _, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(
            clinic, phone, fictional_phone(), "Kamla Devi", kamla["date_of_birth"]
        )
    assert (opened.status_code, opened.json()["status"]) == (200, "pending")
    assert await claim_row(clinic, claim) == ("pending", None, "none")

    ends = await window_end(clinic, claim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 1
    assert await claim_row(clinic, claim) == ("held", "caregivers_not_told", "none")
    assert await links_of(clinic, kamla["person_id"]) == [("parent", "active", True, True, False)]

    desk = await login(clinic.desk, "desk")
    queue = await review_queue(clinic)
    [item] = queue["items"]
    assert (item["claim_id"], item["kind"], item["hold_reason"]) == (claim, "held", "caregivers_not_told")
    upheld = await outside(
        clinic.desk.post(f"{REVIEW}/{claim}/uphold", headers={**desk, "If-Match": queue["etags"][claim]})
    )
    assert (upheld.status_code, upheld.json()["status"]) == (200, "completed")
    assert ("parent", "revoked", False, False, False) in await links_of(clinic, kamla["person_id"])


async def test_a_name_edited_during_the_window_cancels_the_claim(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review 2: the claim keeps a keyed hash of the name and birth date it matched; a desk edit of
    either during the window cancels it at the end instead of moving the person."""
    _, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(
            clinic, phone, fictional_phone(), "Kamla Devi", kamla["date_of_birth"]
        )
    assert opened.status_code == 200, opened.text
    [stored] = await clinic.rows("SELECT subject_bidx FROM profile_claims WHERE id = :id", id=claim)
    assert stored.subject_bidx is not None
    assert b"Kamla" not in bytes(stored.subject_bidx)
    await taken(clinic)
    await clinic.rows(
        "UPDATE patients SET full_name = 'Kamla Devi Sharma' WHERE id = :id RETURNING id",
        id=kamla["person_id"],
    )

    ends = await window_end(clinic, claim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 1
    assert (await claim_row(clinic, claim))[0] == "cancelled"
    assert await links_of(clinic, kamla["person_id"]) == [("parent", "active", True, True, False)]
    [cancelled] = await clinic.rows(
        "SELECT args_json::text AS args FROM audit_log "
        "WHERE action = 'family.profile_claim_cancelled' AND entity_id = :id",
        id=claim,
    )
    assert '"reason": "details_changed"' in cancelled.args


async def test_a_claim_answer_says_nothing_of_another_numbers_claim(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review 3: the claimant's own open claim is refused before anything is matched, and a match on
    a person another number already claims answers like the third mismatch, uses the code up, commits its
    audit entry and holds the first claim for the desk."""
    _, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    first = fictional_phone()
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(clinic, phone, first, "Kamla Devi", kamla["date_of_birth"])
        assert opened.status_code == 200, opened.text

        # The same number again, with details that match nobody: its own claim answers, nothing is read.
        again, _, answer = await try_claim(clinic, phone, first, "Nobody Known", kamla["date_of_birth"])
        assert answer_of(answer) == (409, "CONFLICT")
        [challenge] = await clinic.rows("SELECT consumed_at FROM otp_challenges WHERE id = :id", id=again)
        assert challenge.consumed_at is None

        # Another number with the right details: the generic refusal, and the code is used up.
        second, body, answer = await try_claim(
            clinic, phone, fictional_phone(), "Kamla Devi", kamla["date_of_birth"]
        )
        assert answer_of(answer) == (422, "claim_refused")
        retry = await outside(phone.post(f"{CLAIMS}/{second}/verify", json=body))
        assert answer_of(retry) == (400, "OTP_EXPIRED")

    assert await claim_row(clinic, claim) == ("held", "contested", "none")
    contested = await clinic.rows(
        "SELECT result FROM audit_log WHERE action = 'family.profile_claim_contested' AND entity_id = :id",
        id=claim,
    )
    assert [row.result for row in contested] == ["CLAIM_REFUSED"]
    await taken(clinic)
    ends = await window_end(clinic, claim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 0


async def test_a_claim_after_a_rejected_one_waits_for_the_desk(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review 4: once the family disputed a number's claim on a person and the desk rejected it, that
    number's next claim on the person opens held and never completes by itself."""
    csrf, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    claimant = fictional_phone()
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(clinic, phone, claimant, "Kamla Devi", kamla["date_of_birth"])
        assert opened.status_code == 200, opened.text
        disputed = await outside(clinic.phone.post(f"{CLAIMS}/{claim}/dispute", headers=csrf))
        assert disputed.status_code == 200, disputed.text
        desk = await login(clinic.desk, "desk")
        queue = await review_queue(clinic)
        rejected = await outside(
            clinic.desk.post(
                f"{REVIEW}/{claim}/reject",
                json={"reason": "The family did not agree."},
                headers={**desk, "If-Match": queue["etags"][claim]},
            )
        )
        assert rejected.status_code == 200, rejected.text

        again, _, reopened = await try_claim(clinic, phone, claimant, "Kamla Devi", kamla["date_of_birth"])
        assert (reopened.status_code, reopened.json()["status"]) == (200, "held")

    assert (await claim_row(clinic, again))[:2] == ("held", "earlier_dispute")
    await taken(clinic)
    ends = await window_end(clinic, again)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 0
    assert await links_of(clinic, kamla["person_id"]) == [("parent", "active", True, True, False)]


async def test_a_caregivers_objection_to_a_held_claim_reaches_the_desk(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review of the held claims, 1: a caregiver's objection to a held claim is recorded on it once,
    with its audit entry, and the desk sees it with the claim; after the claimant cancels, the number's next
    claim on the person waits for the desk too."""
    caregiver = fictional_phone()
    csrf, _, members = await family_of_three(clinic, caregiver)
    kamla = members["Kamla Devi"]
    claimant = fictional_phone()
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(clinic, phone, claimant, "Kamla Devi", kamla["date_of_birth"])
    assert opened.status_code == 200, opened.text
    ends = await window_end(clinic, claim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 1
    assert (await claim_row(clinic, claim))[:2] == ("held", "caregivers_not_told")

    [listed] = (await outside(clinic.phone.get(CLAIMS))).json()["claims"]
    assert (listed["status"], listed["objected"]) == ("held", False)
    objected = await outside(clinic.phone.post(f"{CLAIMS}/{claim}/dispute", headers=csrf))
    assert objected.status_code == 200, objected.text
    assert (objected.json()["status"], objected.json()["objected"]) == ("held", True)
    again = await outside(clinic.phone.post(f"{CLAIMS}/{claim}/dispute", headers=csrf))
    assert (again.status_code, again.json()["objected"]) == (200, True)
    [row] = await clinic.rows(
        "SELECT status, disputed_by IS NOT NULL AS by, disputed_at IS NOT NULL AS at, version "
        "FROM profile_claims WHERE id = :id",
        id=claim,
    )
    assert tuple(row) == ("held", True, True, 3)  # opened, held, objected
    [audited] = await clinic.rows(
        "SELECT count(*) AS n FROM audit_log "
        "WHERE action = 'family.profile_claim_disputed' AND entity_id = :id",
        id=claim,
    )
    assert audited.n == 1

    await login(clinic.desk, "desk")
    [item] = (await review_queue(clinic))["items"]
    assert (item["claim_id"], item["kind"], item["hold_reason"]) == (claim, "held", "caregivers_not_told")
    assert item["disputed_by_last4"] == caregiver[-4:]
    assert item["disputed_at"] is not None

    async with clinic.another_phone() as mine:
        headers = await clinic.sign_in(claimant, mine)
        cancelled = await outside(mine.post(f"{CLAIMS}/{claim}/cancel", headers=headers))
    assert cancelled.status_code == 204, cancelled.text
    assert (await claim_row(clinic, claim))[:2] == ("cancelled", "caregivers_not_told")
    async with clinic.another_phone() as phone:
        reclaim, _, reopened = await try_claim(clinic, phone, claimant, "Kamla Devi", kamla["date_of_birth"])
    assert (reopened.status_code, reopened.json()["status"]) == (200, "held")
    assert (await claim_row(clinic, reclaim))[:2] == ("held", "earlier_dispute")


async def test_a_contested_claim_is_not_cleared_by_cancelling_and_claiming_again(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review of the held claims, 2: the claimant cannot cancel a contested claim before the desk
    decides it, and a contested claim that ended otherwise keeps its hold reason, so the number's next claim
    on the person is held as contested too."""
    _, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    first = fictional_phone()
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(clinic, phone, first, "Kamla Devi", kamla["date_of_birth"])
        assert opened.status_code == 200, opened.text
        _, _, contest = await try_claim(
            clinic, phone, fictional_phone(), "Kamla Devi", kamla["date_of_birth"]
        )
        assert answer_of(contest) == (422, "claim_refused")
    assert (await claim_row(clinic, claim))[:2] == ("held", "contested")

    async with clinic.another_phone() as mine:
        headers = await clinic.sign_in(first, mine)
        refused = await outside(mine.post(f"{CLAIMS}/{claim}/cancel", headers=headers))
    assert (refused.status_code, refused.json()["reason"]) == (409, "claim_under_review")
    assert (await claim_row(clinic, claim))[:2] == ("held", "contested")

    # A contested claim that ended before this check existed, by a cancel the claimant made then.
    await clinic.rows(
        "UPDATE profile_claims SET status = 'cancelled', closed_at = now() WHERE id = :id RETURNING id",
        id=claim,
    )
    async with clinic.another_phone() as phone:
        reclaim, _, reopened = await try_claim(clinic, phone, first, "Kamla Devi", kamla["date_of_birth"])
    assert (reopened.status_code, reopened.json()["status"]) == (200, "held")
    assert (await claim_row(clinic, reclaim))[:2] == ("held", "contested")
    await taken(clinic)
    ends = await window_end(clinic, reclaim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 0
    assert await links_of(clinic, kamla["person_id"]) == [("parent", "active", True, True, False)]


async def test_a_held_claim_contested_by_another_number_waits_for_the_desk(
    clinic: Clinic, session_factory: Factory
) -> None:
    """Security review of the held claims, 3: a claim already held because no caregiver was told becomes
    contested when another number claims the person, so its claimant cannot cancel it, and the number's next
    claim after the desk closes it is held as contested too."""
    _, _, members = await family_of_three(clinic, fictional_phone())
    kamla = members["Kamla Devi"]
    first = fictional_phone()
    async with clinic.another_phone() as phone:
        claim, _, opened = await try_claim(clinic, phone, first, "Kamla Devi", kamla["date_of_birth"])
    assert opened.status_code == 200, opened.text
    ends = await window_end(clinic, claim)
    assert await complete_due(clinic, session_factory, ends + timedelta(seconds=1)) == 1
    assert (await claim_row(clinic, claim))[:2] == ("held", "caregivers_not_told")

    async with clinic.another_phone() as phone:
        _, _, contest = await try_claim(
            clinic, phone, fictional_phone(), "Kamla Devi", kamla["date_of_birth"]
        )
    assert answer_of(contest) == (422, "claim_refused")
    assert (await claim_row(clinic, claim))[:2] == ("held", "contested")
    [held] = await clinic.rows(
        "SELECT count(*) AS n FROM audit_log WHERE action = 'family.profile_claim_held' AND entity_id = :id "
        "AND args_json->>'reason' = 'contested'",
        id=claim,
    )
    assert held.n == 1

    async with clinic.another_phone() as mine:
        headers = await clinic.sign_in(first, mine)
        refused = await outside(mine.post(f"{CLAIMS}/{claim}/cancel", headers=headers))
    assert (refused.status_code, refused.json()["reason"]) == (409, "claim_under_review")
    assert (await claim_row(clinic, claim))[:2] == ("held", "contested")

    await clinic.rows(  # it ended some other way; the row keeps its hold reason
        "UPDATE profile_claims SET status = 'cancelled', closed_at = now() WHERE id = :id RETURNING id",
        id=claim,
    )
    async with clinic.another_phone() as phone:
        reclaim, _, reopened = await try_claim(clinic, phone, first, "Kamla Devi", kamla["date_of_birth"])
    assert (reopened.status_code, reopened.json()["status"]) == (200, "held")
    assert (await claim_row(clinic, reclaim))[:2] == ("held", "contested")
