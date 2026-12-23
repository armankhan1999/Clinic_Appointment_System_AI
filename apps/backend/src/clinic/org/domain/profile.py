"""The doctor profile's states and rules (E09-S01; backend LLD 7.3 doctors).

draft -> published happens only when a second person with `profile.publish` approves; the last editor
cannot (`ck_doctors_profile_published` holds the same rule). Any edit returns a published profile to draft,
because the columns patients read are the ones being edited: nothing unapproved is shown. A new registration
number or HPR ID clears the registration check, which was about the old number.
"""

import re
import unicodedata
from typing import Final, Literal
from uuid import UUID

type ProfileStatus = Literal["draft", "pending_approval", "published", "unpublished"]

PUBLISHABLE: Final[frozenset[str]] = frozenset({"draft", "pending_approval", "unpublished"})
REGISTRATION_FIELDS: Final = frozenset({"registration_council", "registration_number", "hpr_id"})
# BCP 47 as the profile needs it: a language subtag, then script, region or variant subtags ("hi", "en-IN").
LANGUAGE_TAG: Final = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}$")
_SLUG_JUNK: Final = re.compile(r"[^a-z0-9]+")


def slug_for(name: str, doctor_id: UUID, *, taken: bool) -> str:
    """A readable, stable address part for the doctor's public page (`ck_doctors_slug`: 3 to 80 of a-z, 0-9
    and -). A clash with another doctor's slug adds part of the id."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = _SLUG_JUNK.sub("-", plain).strip("-")[:66].strip("-") or "doctor"
    suffix = doctor_id.hex[-8:]
    slug = f"{base}-{suffix}" if taken or len(base) < 3 else base
    return slug[:80]
