"""Branch (facility) rules (E01-S01, E01-S02): pure checks, no I/O."""

import re
from collections.abc import Mapping
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import phonenumbers

from clinic.shared.errors import FieldProblem

CODE: Final = re.compile(r"[a-z0-9_]{2,20}")
KINDS: Final = ("hospital", "clinic", "satellite", "diagnostic_centre")
STATUSES: Final = ("setup", "active", "inactive")
# Appointment states that hold a slot (E01-S02-T01). Phase 1 knows `booked`; the others come with payments and
# the HIS slot master, and count the same way.
SLOT_OCCUPYING: Final = ("pending_payment", "pending_his", "booked", "booked_pay_at_counter")
# Where staff ask for more facilities (frontend LLD 12.5 /settings/billing).
UPGRADE_URL: Final = "/settings/billing?request=limit.branches"


def is_time_zone(name: str) -> bool:
    """An IANA zone name such as Asia/Kolkata; `India/Delhi` is not one."""
    if not name or name.startswith("/") or ".." in name:
        return False
    try:
        ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        return False
    return True


def e164(raw: str) -> str | None:
    """The number in E.164 form, or None. It must be written with its country code (+91...)."""
    value = raw.strip()
    if not value.startswith("+"):
        return None
    try:
        parsed = phonenumbers.parse(value, None)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(parsed):
        return None
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def detail_problems(details: Mapping[str, object]) -> tuple[dict[str, object], list[FieldProblem]]:
    """Checks the fields the API cannot check alone and returns them normalised, with one problem per field
    (E01-S01-AC2). The code's uniqueness needs the database and is checked by the caller."""
    clean = dict(details)
    problems: list[FieldProblem] = []
    zone = details.get("timezone")
    if isinstance(zone, str) and not is_time_zone(zone):
        problems.append(
            FieldProblem("/timezone", "invalid_time_zone", "Use an IANA time zone, such as Asia/Kolkata.")
        )
    phone = details.get("phone")
    if isinstance(phone, str):
        number = e164(phone)
        if number is None:
            problems.append(
                FieldProblem(
                    "/phone",
                    "invalid_phone",
                    "Enter the number with its country code, such as +91 80 4000 1234.",
                )
            )
        else:
            clean["phone"] = number
    code = details.get("code")
    if isinstance(code, str) and CODE.fullmatch(code) is None:
        problems.append(
            FieldProblem("/code", "invalid_code", "Use 2 to 20 lower-case letters, digits or underscores.")
        )
    return clean, problems
