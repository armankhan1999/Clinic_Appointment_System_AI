"""The hospital's family settings through the real staff API and database (E06-S10-AC1 to AC5), and what
they change for the members already on a number (E06-S02-AC4)."""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings

from .api_harness import login
from .factories import fictional_phone
from .family_harness import FAMILY, Clinic, open_clinic, outside, years_ago

SETTINGS = "/api/v1/tenant/settings/family"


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


async def test_the_member_limit_and_relationships_are_the_hospitals_and_only_an_admin_changes_them(
    clinic: Clinic,
) -> None:
    desk = await login(clinic.desk, "desk")
    admin = await login(clinic.admin, "admin")
    shown = await outside(clinic.admin.get(SETTINGS))
    assert shown.status_code == 200, shown.text
    assert (shown.json()["max_members"], shown.json()["accounts_over_limit"]) == (6, 0)
    assert all(r["offered"] and r["label_en"] is None for r in shown.json()["relationships"])  # E06-S10-AC1
    etag = shown.headers["ETag"]

    not_admin = await outside(
        clinic.desk.patch(SETTINGS, json={"max_members": 4}, headers={**desk, "If-Match": etag})
    )
    assert not_admin.status_code == 403
    unmatched = await outside(clinic.admin.patch(SETTINGS, json={"max_members": 4}, headers=admin))
    assert unmatched.status_code == 428
    eight = await outside(
        clinic.admin.patch(SETTINGS, json={"max_members": 8}, headers={**admin, "If-Match": etag})
    )
    assert eight.status_code == 422  # E06-S10-AC2
    assert "ABDM-1124" in eight.json()["errors"][0]["message"]
    half_label = {"code": "sibling", "offered": True, "label_en": "Brother or sister"}
    for bad in ([half_label], [{"code": "cousin", "offered": True}]):
        answer = await outside(
            clinic.admin.patch(SETTINGS, json={"relationships": bad}, headers={**admin, "If-Match": etag})
        )
        assert answer.status_code == 422, answer.text  # E06-S10-AC4: both languages; no new codes

    # A caregiver with 4 members, then the limit goes down to 3 (E06-S10-AC3).
    csrf = await clinic.sign_in(fictional_phone())
    today = date.fromisoformat((await outside(clinic.phone.get(FAMILY))).json()["today"])
    adult = clinic.notices["consent_text"]
    members = (
        ("Meera Iyer", "self", 35),
        ("Suresh Iyer", "spouse", 38),
        ("Lakshmi Iyer", "parent", 64),
        ("Gopal Iyer", "sibling", 30),
    )
    for name, relationship, years in members:
        answer = await clinic.add(
            csrf, full_name=name, date_of_birth=years_ago(today, years), sex="female",
            relationship=relationship, notice_version_id=adult,
        )  # fmt: skip
        assert answer.status_code == 201, answer.text
    labelled = {
        "code": "sibling",
        "offered": False,
        "label_en": "Brother or sister",
        "label_hi": "भाई या बहन",
    }
    lowered = await outside(
        clinic.admin.patch(
            SETTINGS,
            json={"max_members": 3, "relationships": [labelled]},
            headers={**admin, "If-Match": etag},
        )
    )
    assert lowered.status_code == 200, lowered.text
    assert (lowered.json()["max_members"], lowered.json()["accounts_over_limit"]) == (3, 1)
    stale = await outside(
        clinic.admin.patch(SETTINGS, json={"max_members": 5}, headers={**admin, "If-Match": etag})
    )
    assert stale.status_code == 412

    family = (await outside(clinic.phone.get(FAMILY))).json()
    assert (len(family["members"]), family["room_left"]) == (4, 0), "existing members stay"
    assert "sibling" not in {r["code"] for r in family["relationships"]}
    assert "sibling" in {m["relationship"] for m in family["members"]}, "an existing link keeps its code"
    full = await clinic.add(
        csrf, full_name="Anil Iyer", date_of_birth=years_ago(today, 8), sex="male", relationship="child",
        notice_version_id=clinic.notices["guardian_consent"],
    )  # fmt: skip
    assert (full.status_code, full.json()["code"], full.json()["reason"]) == (
        409,
        "PLAN_LIMIT_REACHED",
        "family_members",
    )
    assert "front desk" in full.json()["detail"]
    assert "upgrade" not in full.text.lower()  # E06-S02-AC4

    # The desk adds to a number it found: consent heard at the desk, by that staff member.
    [holder] = await clinic.rows("select id from account_holders order by created_at desc limit 1")
    persons = f"/api/v1/account-holders/{holder.id}/persons"
    listed = await outside(clinic.desk.get(persons))
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["members"]) == 4
    other = await outside(clinic.desk.get(f"/api/v1/account-holders/{uuid.uuid7()}/persons"))
    assert other.status_code == 404
    raised = await outside(
        clinic.admin.patch(
            SETTINGS, json={"max_members": 5}, headers={**admin, "If-Match": lowered.headers["ETag"]}
        )
    )
    assert raised.status_code == 200
    at_desk = await outside(
        clinic.desk.post(
            persons,
            json={"full_name": "Anil Iyer", "date_of_birth": years_ago(today, 70), "sex": "male",
                  "relationship": "grandparent", "notice_version_id": adult, "consent_method": "verbal",
                  "verbal_consent_recorded": True},
            headers={**desk, "Idempotency-Key": "desk-add-0001"},
        )
    )  # fmt: skip
    assert at_desk.status_code == 201, at_desk.text
    [heard] = await clinic.rows(
        "select actor_kind, channel, actor_id is not null as by_staff from consent_records "
        "where patient_id = :p",
        p=at_desk.json()["person_id"],
    )
    assert tuple(heard) == ("staff_verbal", "desk", True)

    # E06-S10-AC5
    [audit] = await clinic.rows(
        "select count(*) as n, bool_and(before_hash is not null and after_hash is not null and request_id "
        "is not null and user_agent = 'pytest-desk') as complete from audit_log "
        "where action = 'settings.family.updated'"
    )
    assert tuple(audit) == (2, True)
