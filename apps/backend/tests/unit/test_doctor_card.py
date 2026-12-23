"""The doctor card (E09-S04-AC1, AC2): published fields only, none the tenant hides, and a Book payload that
names a public page and nothing else."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from clinic.org.app.directory import BranchPlace, CardTap, DirectoryDoctor, NextSlot
from clinic.org.app.doctor_card import NOT_TAKING, card_slug, doctor_card, tap_reply

RAO = DirectoryDoctor(
    slug="dr-meera-rao", name="Dr. Meera Rao", specialty="Orthopaedics", department="Orthopaedics",
    qualifications="MBBS, MS (Ortho)", languages=["English", "Hindi"], consult_modes=["in_person"], bio=None,
    bio_ai_assisted=False, fee_paise=50_000, registration_council="KMC", registration_number="12345",
    hpr_id=None, registration_checked=True, branches=[BranchPlace("Whitefield", "Bengaluru")],
    next_slot=NextSlot(datetime(2031, 3, 17, 3, 30, tzinfo=UTC), "Whitefield", "Asia/Kolkata"),
    distance_km=None,
)  # fmt: skip


def test_the_card_shows_the_published_fields_in_the_hospitals_time() -> None:
    card = doctor_card(RAO)
    assert (card.title, card.book_payload) == ("Dr. Meera Rao", "book:dr-meera-rao")
    assert card.lines == (
        "MBBS, MS (Ortho)",
        "Orthopaedics",
        "Speaks English, Hindi",
        "Next free: Mon 17 Mar, 9:00 AM at Whitefield",
        "Fee: ₹500",
    )


def test_a_field_the_hospital_hides_is_not_on_the_card() -> None:
    hidden = replace(RAO, qualifications=None, languages=None, fee_paise=None, next_slot=None)
    assert doctor_card(hidden).lines == ("Orthopaedics",)
    assert all("12345" not in line and "KMC" not in line for line in doctor_card(RAO).lines)


@pytest.mark.parametrize(
    ("payload", "slug"),
    [
        ("book:dr-meera-rao", "dr-meera-rao"),
        ("book:", None),
        ("book:../admin", None),
        ("book:dr rao", None),
        ("book:Dr-Rao", None),
        ("book:dr-r\u0101o", None),
        ("cancel:dr-meera-rao", None),
        ("book:" + "a" * 81, None),
        ("book:" + "a" * 80, "a" * 80),
    ],
)
def test_only_a_book_payload_naming_a_page_is_read(payload: str, slug: str | None) -> None:
    assert card_slug(payload) == slug


def test_a_tap_books_a_published_doctor_and_offers_others_for_one_who_is_not() -> None:
    iyer = replace(RAO, slug="dr-meera-iyer", name="Dr. Meera Iyer")
    assert tap_reply(CardTap(RAO, [])).book_slug == "dr-meera-rao"
    offered = tap_reply(CardTap(None, [RAO, iyer]))
    assert (offered.book_slug, [card.book_payload for card in offered.cards]) == (
        None,
        ["book:dr-meera-rao", "book:dr-meera-iyer"],
    )
    nobody = tap_reply(CardTap(None, []))
    assert (nobody.book_slug, nobody.cards) == (None, ())
    assert [offered.text, nobody.text] == [
        f"{NOT_TAKING} Other doctors in the same department:",
        f"{NOT_TAKING} Tell us which department you need and we will find a doctor.",
    ]
