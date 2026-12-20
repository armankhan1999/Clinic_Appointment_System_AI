"""Who a booking is for (E06-S03-AC1, AC3, AC4, AC5): the picker rows of a holder and the binding of a booking
to a person linked to that holder, on the real database."""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from clinic.config import Settings
from clinic.identity.app.patient_sessions import patient_context
from clinic.identity.app.staff_auth import Client
from clinic.patients.app.family import FamilyLinks, PickerRow
from clinic.shared.errors import NotFound
from clinic.shared.tenancy import TENANT_1_ID, Actor, TenantContext, tenant_scope

from .factories import fictional_phone
from .family_harness import Clinic, open_clinic, outside

BROWSER = Client("192.0.2.10", "pytest-phone")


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


def as_holder(holder_id: uuid.UUID) -> TenantContext:
    base = TenantContext(TENANT_1_ID, Actor("system", "test"), "patient", "picker-test")
    return patient_context(base, holder_id)


async def holder_of(clinic: Clinic, person_id: str) -> uuid.UUID:
    [row] = await clinic.rows("select account_holder_id from family_links where patient_id = :p", p=person_id)
    return uuid.UUID(str(row.account_holder_id))


async def test_the_picker_lists_each_bookable_person_and_a_booking_binds_only_to_the_holders_own(
    clinic: Clinic,
) -> None:
    family: FamilyLinks = clinic.app.state.patients.family
    adult, guardian = clinic.notices["consent_text"], clinic.notices["guardian_consent"]

    csrf = await clinic.sign_in(fictional_phone())
    asha = await clinic.add(
        csrf, full_name="Asha Verma", date_of_birth="1985-02-14", sex="female", relationship="self",
        notice_version_id=adult,
    )  # fmt: skip
    rohan = await clinic.add(
        csrf, full_name="Rohan Verma", date_of_birth="2015-07-03", sex="male", relationship="child",
        notice_version_id=guardian,
    )  # fmt: skip
    assert (asha.status_code, rohan.status_code) == (201, 201), rohan.text
    caregiver = await holder_of(clinic, asha.json()["person_id"])

    with tenant_scope(as_holder(caregiver)):
        english = await family.persons_for_holder(caregiver, "en-IN")
        hindi = await family.persons_for_holder(caregiver, "hi-IN")
        # E06-S03-AC3: the person comes from the holder's own links, with name, relationship and birth date.
        bound = await family.bound(caregiver, uuid.UUID(rohan.json()["person_id"]), BROWSER)

    # E06-S03-AC1: each member as `Name (relationship, DOB)`, then `Someone new`.
    assert english.rows == (
        PickerRow(uuid.UUID(asha.json()["person_id"]), "Asha Verma (self, 14 Feb 1985)"),
        PickerRow(uuid.UUID(rohan.json()["person_id"]), "Rohan Verma (child, 03 Jul 2015)"),
        PickerRow(None, "Someone new"),
    )
    assert not english.skip
    assert [row.label for row in hindi.rows][1:] == ["Rohan Verma (संतान, 03 जुलाई 2015)", "कोई नया व्यक्ति"]
    assert (bound.full_name, bound.relationship) == ("Rohan Verma", "child")
    assert bound.date_of_birth == date(2015, 7, 3)

    # E06-S03-AC4: a number with only its own person skips the picker.
    other = await clinic.sign_in(fictional_phone())
    alone = await outside(
        clinic.phone.post(
            "/api/patient/v1/family",
            json={
                "full_name": "Meera Iyer",
                "date_of_birth": "1990-05-01",
                "sex": "female",
                "relationship": "self",
                "notice_version_id": adult,
            },
            headers={**other, **clinic.key()},
        )
    )
    assert alone.status_code == 201, alone.text
    stranger = await holder_of(clinic, alone.json()["person_id"])

    with tenant_scope(as_holder(stranger)):
        assert (await family.persons_for_holder(stranger, "en")).skip
        # E06-S03-AC5: another number's child is the same 404 as nobody, and the attempt is audited.
        with pytest.raises(NotFound):
            await family.bound(stranger, uuid.UUID(rohan.json()["person_id"]), BROWSER)
        with pytest.raises(NotFound):
            await family.bound(stranger, uuid.uuid7(), BROWSER)

    attempts = await clinic.rows(
        "select entity_id, result, args_json ->> 'account_holder_id' as holder from audit_log "
        "where action = 'security.idor_attempt' order by id"
    )
    first, second = attempts
    assert (first.entity_id, first.result, first.holder) == (
        rohan.json()["person_id"],
        "DENIED",
        str(stranger),
    )
    assert (second.result, second.holder) == ("DENIED", str(stranger))
