"""The doctor card a patient receives and forwards (E09-S04; backend LLD 7.4): built from the directory's
entry, so it holds published fields only and none the tenant hides (E09-S08), and a Book button whose payload
names the doctor's public page, never an id."""

import re
from dataclasses import dataclass
from typing import Final
from zoneinfo import ZoneInfo

from clinic.domain.slots import format_time_12h
from clinic.org.app.directory import CardTap, DirectoryDoctor

BOOK_PREFIX: Final = "book:"
SLUG: Final = re.compile(r"[a-z0-9-]{3,80}")  # the public page's slug, as GET /doctors/{slug} takes it
NOT_TAKING: Final = "This doctor is not taking bookings at the moment."
OTHERS: Final = "Other doctors in the same department:"
NO_OTHERS: Final = "Tell us which department you need and we will find a doctor."
WEEKDAYS: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS: Final = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass(frozen=True, slots=True)
class DoctorCard:
    slug: str
    title: str
    lines: tuple[str, ...]
    book_payload: str


def rupees(paise: int) -> str:
    whole, part = divmod(paise, 100)
    return f"₹{whole:,}" if part == 0 else f"₹{whole:,}.{part:02d}"


def doctor_card(doctor: DirectoryDoctor) -> DoctorCard:
    """A hidden field is None in the entry and so never reaches the card (E09-S04-AC2)."""
    lines: list[str] = []
    if doctor.qualifications:
        lines.append(doctor.qualifications)
    if doctor.department:
        lines.append(doctor.department)
    if doctor.languages:
        lines.append("Speaks " + ", ".join(doctor.languages))
    if doctor.next_slot is not None:
        local = doctor.next_slot.start.astimezone(ZoneInfo(doctor.next_slot.time_zone))
        day = f"{WEEKDAYS[local.weekday()]} {local.day} {MONTHS[local.month - 1]}"
        lines.append(f"Next free: {day}, {format_time_12h(local)} at {doctor.next_slot.branch_name}")
    if doctor.fee_paise is not None:
        lines.append(f"Fee: {rupees(doctor.fee_paise)}")
    return DoctorCard(doctor.slug, doctor.name, tuple(lines), BOOK_PREFIX + doctor.slug)


def card_slug(payload: str) -> str | None:
    """The public page a Book tap names; None for any other payload."""
    if not payload.startswith(BOOK_PREFIX):
        return None
    slug = payload.removeprefix(BOOK_PREFIX)
    return slug if SLUG.fullmatch(slug) else None


@dataclass(frozen=True, slots=True)
class TapReply:
    """What a Book tap answers: open booking for `book_slug`, or say why not and offer `cards`."""

    book_slug: str | None
    text: str | None
    cards: tuple[DoctorCard, ...]


def tap_reply(tap: CardTap) -> TapReply:
    """The refusal names no one: nothing about a doctor who is not published leaves the server."""
    if tap.doctor is not None:
        return TapReply(tap.doctor.slug, None, ())
    if not tap.others:
        return TapReply(None, f"{NOT_TAKING} {NO_OTHERS}", ())
    return TapReply(None, f"{NOT_TAKING} {OTHERS}", tuple(doctor_card(other) for other in tap.others))
