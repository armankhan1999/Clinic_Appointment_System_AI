"""Rules of the privacy settings a hospital's DPO keeps (E02-S01; data LLD 3.15, 5.1).

- Retention: one period per data category; each category belongs to one class of `platform.retention_classes`
  and no period goes below its class's floor. Audit and security logs are never kept less than 365 days
  (E02-S01-AC2, NFR-PRIV-2); revision 0044 refuses that in the database too.
- Contacts: one DPO, one grievance officer and one breach contact per hospital.
- Audit rows keep only SHA-256 hashes of their before and after images (AuditWriter), so contact details and
  wording never sit in the audit log (E02-S01-T06).
"""

import hashlib
import unicodedata
from collections.abc import Mapping
from typing import Final, Literal, TypeIs, get_args

from clinic.shared.errors import ProblemError
from clinic.shared.unicode_safety import ignorable

type ContactRole = Literal["dpo", "grievance_officer", "breach_contact"]
type RetentionAction = Literal["delete", "anonymise"]

CONTACT_ROLES: Final[tuple[ContactRole, ...]] = get_args(ContactRole.__value__)
LOG_FLOOR_DAYS: Final = 365

# The categories of data LLD 3.15 and the class each belongs to (section 5.1). The retention job (E02-S05)
# adds a category here together with the code that applies it.
CATEGORIES: Final[Mapping[str, str]] = {
    "audit_log": "RC-AUDIT",
    "security_log": "RC-SEC",
    "chat_messages": "RC-COMM",
    "call_recordings": "RC-COMM",
    "transcripts": "RC-COMM",
    "prescriptions": "RC-CLIN",
    "reports": "RC-CLIN",
}
LOG_CATEGORIES: Final = frozenset({"audit_log", "security_log"})
# The categories the nightly job applies (revision 0055's retention_batch). The dry run counts every category;
# audit rows wait for their chain's anchor (E02-S09-T03), recordings and clinical records for the deletion of
# every version of their S3 objects (data LLD 5.2), so their rules cannot be enabled yet.
APPLIED_CATEGORIES: Final = frozenset({"chat_messages", "transcripts", "security_log"})
NOTICE_LOCALES: Final = frozenset({"en", "hi"})
# Hindi spells some conjuncts with the zero-width joiner and non-joiner; every other invisible is refused.
_JOINERS: Final = frozenset({"\u200c", "\u200d"})


class RetentionBelowMinimum(ProblemError):  # noqa: N818  # name fixed by backend LLD 11.1
    """A period below its class's floor; audit and security logs keep at least 365 days (E02-S01-AC2)."""

    code = "RETENTION_BELOW_MINIMUM"
    status = 422
    title = "Retention period below the legal minimum"


class RetentionNotApplied(ProblemError):  # noqa: N818  # problem names end in what happened
    """The category's rule cannot run yet: the nightly job does not apply it (APPLIED_CATEGORIES)."""

    code = "RETENTION_NOT_APPLIED"
    status = 409
    title = "This category is not deleted automatically yet"


class RetentionDryRunRequired(ProblemError):  # noqa: N818  # problem names end in what happened
    """A rule is enabled only after a dry run of its current period within the last 7 days (data LLD 5.2)."""

    code = "RETENTION_DRY_RUN_REQUIRED"
    status = 409
    title = "Run a dry run first"


def is_contact_role(value: str) -> TypeIs[ContactRole]:
    return value in CONTACT_ROLES


def floor_of(category: str, class_floor: int) -> int:
    return max(class_floor, LOG_FLOOR_DAYS) if category in LOG_CATEGORIES else class_floor


def text_sha256(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


def has_invisible(text: str) -> bool:
    """An invisible or control character other than a line break, a tab or a Hindi joiner."""
    return any(
        character not in "\n\t"
        and character not in _JOINERS
        and (ignorable(character) or unicodedata.category(character) == "Cc")
        for character in text
    )
