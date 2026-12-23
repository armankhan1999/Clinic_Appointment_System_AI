"""The patient doctor directory (E09-S03-T02): published profiles only, ordered by next free slot, then
distance to the branch, then language (AC1), with the fields each card needs, cursor pages (AC4), and no other
doctor reachable by slug."""

import base64
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.db.models import Doctor, StaffUser
from clinic.org.app import directory as directory_module
from clinic.org.app.directory import Directory, DirectoryQuery
from clinic.org.app.fee_master import FeeMaster
from clinic.org.domain.ranking import ORDER_RULE
from clinic.org.infra.models import FeeSchedule
from clinic.scheduling.app.availability import Availability
from clinic.scheduling.contracts import last_completed_visit
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.api.pagination import Cursors, InvalidCursor
from clinic.shared.errors import NotFound
from clinic.shared.geo import GeoPoint

from ..api_harness import add_staff
from ..scheduling.chain import MONDAY, NOW, build_chain

Factory = async_sessionmaker[AsyncSession]
pytestmark = pytest.mark.usefixtures("seeded_platform")
WHITEFIELD = GeoPoint(12.9698, 77.75)
KORAMANGALA = GeoPoint(12.9352, 77.6245)


def directory(session_factory: Factory) -> Directory:
    settings = ClinicSettingsService(session_factory)
    return Directory(
        session_factory,
        settings,
        FeeMaster(last_visit=last_completed_visit),
        Availability(session_factory, settings, clock=lambda: NOW).next_free,
        Cursors(b"directory-test-cursor-key-000000", "doctor-directory"),
    )


async def test_published_doctors_in_the_neutral_order_with_card_fields_and_cursor_pages(
    session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = await build_chain(session_factory, patients=0)
    await add_staff(session_factory, "boss", "admin")
    async with session_factory() as session:
        boss = await session.scalar(select(StaffUser.id).where(StaffUser.username == "boss"))
        published = (
            (chain.rao, "dr-kavya-rao", "KMC-1"),
            (chain.mehta, "dr-arjun-mehta", "KMC-2"),
            (chain.kumar, "dr-ravi-kumar", "KMC-3"),
        )
        for doctor_id, slug, number in published:
            await session.execute(
                update(Doctor)
                .where(Doctor.id == doctor_id)
                .values(
                    profile_status="published",
                    profile_published_by=boss,
                    profile_published_at=NOW,
                    slug=slug,
                    qualifications="MBBS, MS",
                    registration_council="Karnataka Medical Council",
                    registration_number=number,
                )
            )
        session.add(
            FeeSchedule(
                department_id=chain.ortho,
                visit_type="new",
                fee_paise=80_000,
                effective_from=MONDAY - timedelta(days=30),
            )
        )
        await session.commit()
    service = directory(session_factory)

    everyone = await service.search(DirectoryQuery(language="hi", near=KORAMANGALA))
    near_whitefield = await service.search(DirectoryQuery(text="ortho", near=WHITEFIELD))
    near_koramangala = await service.search(DirectoryQuery(text="ortho", near=KORAMANGALA))
    speaks_kannada = await service.search(DirectoryQuery(text="Orthopaedics", language="kn"))
    speaks_hindi = await service.search(DirectoryQuery(text="orthopaedics", language="hi"))
    at_whitefield = await service.search(DirectoryQuery(branch="whitef"))
    free_today = await service.search(DirectoryQuery(within_days=1))
    free_by_monday = await service.search(DirectoryQuery(within_days=2, near=KORAMANGALA))

    assert [d.slug for d in everyone.items] == ["dr-ravi-kumar", "dr-arjun-mehta", "dr-kavya-rao"], (
        "the 08:00 slot comes first whatever the distance or language; Dr Iyer is not published"
    )
    assert everyone.order_rule == ORDER_RULE
    assert [d.slug for d in near_whitefield.items] == ["dr-kavya-rao", "dr-arjun-mehta"], "same slot: nearer"
    assert [d.slug for d in near_koramangala.items] == ["dr-arjun-mehta", "dr-kavya-rao"]
    assert [d.slug for d in speaks_kannada.items] == ["dr-kavya-rao", "dr-arjun-mehta"], "then language"
    assert [d.slug for d in speaks_hindi.items] == ["dr-arjun-mehta", "dr-kavya-rao"]
    assert [d.slug for d in at_whitefield.items] == ["dr-kavya-rao"], (
        "branch filter: Dr Mehta is at Koramangala"
    )
    assert free_today.items == [], "availability filter: the first sessions are on Monday"
    assert [d.slug for d in free_by_monday.items] == ["dr-ravi-kumar", "dr-arjun-mehta", "dr-kavya-rao"]

    rao = near_whitefield.items[0]
    assert (rao.qualifications, rao.registration_number, rao.languages) == ("MBBS, MS", "KMC-1", ["en", "kn"])
    assert rao.next_slot is not None
    assert rao.next_slot.branch_name == "Whitefield"
    assert rao.fee_paise == 80_000, "the listed new-visit fee from the fee master"
    assert rao.distance_km == 0.0
    assert {b.name for b in rao.branches} == {"Whitefield", "Koramangala"}

    monkeypatch.setattr(directory_module, "PAGE_SIZE", 1)
    first = await service.search(DirectoryQuery(text="ortho", near=WHITEFIELD))
    assert first.next_cursor is not None
    assert chain.rao.bytes not in base64.urlsafe_b64decode(first.next_cursor + "=="), (
        "security review: a public cursor holds no doctor id"
    )
    second = await service.search(DirectoryQuery(text="ortho", near=WHITEFIELD, cursor=first.next_cursor))
    assert [d.slug for d in (*first.items, *second.items)] == ["dr-kavya-rao", "dr-arjun-mehta"]
    assert second.next_cursor is None
    with pytest.raises(InvalidCursor):
        await service.search(DirectoryQuery(text="ortho", cursor=first.next_cursor[:-2] + "AA"))

    shown = await service.profile("dr-arjun-mehta")
    assert shown.name == "Dr. Arjun Mehta"
    with pytest.raises(NotFound):
        await service.profile("dr-meera-iyer")


async def test_a_book_tap_on_an_unpublished_doctors_card_offers_their_departments_doctors(
    session_factory: Factory,
) -> None:
    chain = await build_chain(session_factory, patients=0)
    async with session_factory() as session:
        for doctor_id, slug, status in (
            (chain.rao, "dr-kavya-rao", "published"),
            (chain.mehta, "dr-arjun-mehta", "published"),
            (chain.kumar, "dr-ravi-kumar", "published"),
            (chain.iyer, "dr-meera-iyer", "unpublished"),
        ):
            await session.execute(
                update(Doctor).where(Doctor.id == doctor_id).values(profile_status=status, slug=slug)
            )
        await session.commit()
    service = directory(session_factory)

    booked = await service.card_tap("dr-kavya-rao")
    refused = await service.card_tap("dr-meera-iyer")
    unknown = await service.card_tap("dr-nobody")

    assert booked.doctor is not None
    assert (booked.doctor.slug, booked.others) == ("dr-kavya-rao", [])
    assert refused.doctor is None
    assert [d.slug for d in refused.others] == ["dr-arjun-mehta", "dr-kavya-rao"], (
        "Orthopaedics only, in the directory's order; Dr Kumar is in Cardiology"
    )
    assert (unknown.doctor, unknown.others) == (None, [])
