"""Family members through the real patient and staff APIs and database (E06-S02-AC1 to AC5, E06-S07-AC1)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings

from .factories import fictional_phone
from .family_harness import FAMILY, Clinic, open_clinic, outside, years_ago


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


async def test_a_caregiver_adds_family_members_with_consent_and_every_refusal_saves_nothing(
    clinic: Clinic,
) -> None:
    number = fictional_phone()
    csrf = await clinic.sign_in(number)
    family = await outside(clinic.phone.get(FAMILY))
    assert family.status_code == 200, family.text
    today = date.fromisoformat(family.json()["today"])
    assert (family.json()["members"], family.json()["max_members"], family.json()["room_left"]) == ([], 6, 6)
    assert {r["code"] for r in family.json()["relationships"]} == {
        "self",
        "spouse",
        "child",
        "parent",
        "sibling",
        "grandparent",
        "other",
    }
    assert {t["kind"] for t in family.json()["consent_texts"]} == {"consent_text", "guardian_consent"}
    adult, guardian = clinic.notices["consent_text"], clinic.notices["guardian_consent"]

    unkeyed = await outside(clinic.phone.post(FAMILY, json={}, headers=csrf))
    assert (unkeyed.status_code, unkeyed.json()["code"]) == (428, "IDEMPOTENCY_KEY_REQUIRED")
    me = await clinic.add(
        csrf, full_name="Asha Verma", date_of_birth=years_ago(today, 40), sex="female", relationship="self",
        notice_version_id=adult,
    )  # fmt: skip
    assert me.status_code == 201, me.text
    # Until the contract revision, the holder's own person carries the number where Phase 1 reads it, and
    # sealed with its blind index (data LLD 4.4 dual write; E06-S01-T03).
    [mirrored] = await clinic.rows(
        "SELECT phone, phone_last4, phone_ct IS NOT NULL, phone_bidx IS NOT NULL FROM patients "
        "WHERE id = :id",
        id=uuid.UUID(me.json()["person_id"]),
    )
    assert tuple(mirrored) == (number, number[-4:], True, True)

    # E06-S02-AC1: Kamla Devi, 12 Jan 1956, female, parent.
    key = clinic.key()
    kamla = {
        "full_name": "Kamla Devi",
        "date_of_birth": "1956-01-12",
        "sex": "female",
        "relationship": "parent",
        "notice_version_id": adult,
    }
    added = await outside(clinic.phone.post(FAMILY, json=kamla, headers={**csrf, **key}))
    assert added.status_code == 201, added.text
    assert added.json()["relationship"] == "parent"
    replayed = await outside(clinic.phone.post(FAMILY, json=kamla, headers={**csrf, **key}))
    assert (replayed.status_code, replayed.headers["Idempotent-Replayed"]) == (201, "true")
    assert replayed.json()["link_id"] == added.json()["link_id"]
    reused = await outside(
        clinic.phone.post(FAMILY, json={**kamla, "full_name": "Other Name"}, headers={**csrf, **key})
    )
    assert (reused.status_code, reused.json()["reason"]) == (409, "key_reused")
    [consent] = await clinic.rows(
        "select c.purpose, c.actor_kind, c.on_behalf_of_minor, c.channel, c.notice_version_id, "
        "c.recorded_at, l.relationship from family_links l "
        "join consent_records c on c.id = l.consent_record_id "
        "where l.id = :link",
        link=added.json()["link_id"],
    )
    assert consent[:5] == ("booking_and_reminders", "account_holder", False, "web", uuid.UUID(adult))
    assert consent.recorded_at.utcoffset() == timedelta(0)
    assert consent.relationship == "parent"

    # E06-S02-AC2: each boundary is refused per field and saves nothing.
    before = await clinic.rows("select count(*) from patients")
    refused = {
        "/date_of_birth": {
            **kamla,
            "full_name": "Ravi Verma",
            "date_of_birth": (today + timedelta(1)).isoformat(),
        },
        "/full_name": {**kamla, "full_name": "R"},
    }
    refused_too = [
        (
            "/date_of_birth",
            {**kamla, "full_name": "Ravi Verma", "date_of_birth": years_ago(today, 120, days=1)},
        ),
        ("/full_name", {**kamla, "full_name": "R" * 101}),
    ]
    for pointer, body in [*refused.items(), *refused_too]:
        answer = await clinic.add(csrf, **body)
        assert (answer.status_code, answer.json()["code"]) == (422, "VALIDATION_ERROR"), answer.text
        assert [error["pointer"] for error in answer.json()["errors"]] == [pointer]
    assert (
        await clinic.add(csrf, **{**kamla, "full_name": "R" * 100, "relationship": "other"})
    ).status_code == 201
    assert (await clinic.rows("select count(*) from patients"))[0][0] == before[0][0] + 1

    # E06-S02-AC3: the same person, spelled differently, is offered back.
    again = await clinic.add(csrf, **{**kamla, "full_name": "  kamla   DEVI "})
    assert (again.status_code, again.json()["code"]) == (409, "MEMBER_EXISTS")
    assert again.json()["member_id"] == added.json()["person_id"]

    # E06-S07-AC1: a child's consent is the guardian's, on the guardian text.
    child = {
        "full_name": "Rohan Verma",
        "date_of_birth": years_ago(today, 10),
        "sex": "male",
        "relationship": "child",
    }
    wrong_text = await clinic.add(csrf, **child, notice_version_id=adult)
    assert [e["code"] for e in wrong_text.json()["errors"]] == ["consent_changed"]
    rohan = await clinic.add(csrf, **child, notice_version_id=guardian)
    assert (rohan.status_code, rohan.json()["is_guardian"]) == (201, True)
    [minor] = await clinic.rows(
        "select actor_kind, on_behalf_of_minor, notice_version_id from consent_records where patient_id = :p",
        p=rohan.json()["person_id"],
    )
    assert tuple(minor) == ("guardian", True, uuid.UUID(guardian))

    # E06-S02-AC5: the audit row has the request, the place and the hashes, and no name or number.
    audit = await clinic.rows(
        "select args_json::text as args, request_id, ip, user_agent, before_hash, after_hash, entity_type "
        "from audit_log where action = 'family.member_added' order by id"
    )
    assert len(audit) == 4
    for row in audit:
        assert row.request_id
        assert row.ip is not None
        assert (row.user_agent, row.entity_type) == ("pytest-phone", "family_link")
        assert (len(row.before_hash), len(row.after_hash)) == (32, 32)
        assert not {"Kamla", "Rohan", "+1202"} & set(row.args.replace('"', " ").split()), row.args
    events = await clinic.rows("select count(*) from outbox_events where event_type = 'person.registered'")
    assert events[0][0] == 4
