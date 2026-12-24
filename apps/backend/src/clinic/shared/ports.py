"""Ports that several contexts call and one other context implements (backend LLD 6.9).

Compliance implements both: `AuditWriter` writes into the caller's transaction, as Phase 1's
`AuditService.record` does, and `ConsentChecker` reads and appends the consent ledger (E02) the same way.
Each acts for the current tenant (`clinic.shared.tenancy`) only.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

type AuditActorType = Literal["staff", "patient", "system", "agent", "patient_button"]


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One audit row (backend LLD 6.4). `before` and `after` are stored as hashes only, so the row proves what
    changed without holding the values; `args` holds ids and codes and is checked for forbidden keys."""

    action: str
    entity_type: str
    entity_id: str
    result: str = "OK"
    patient_id: UUID | None = None
    branch_id: UUID | None = None
    before: Mapping[str, object] | None = None
    after: Mapping[str, object] | None = None
    args: Mapping[str, object] = field(default_factory=dict)
    ip: str | None = None
    user_agent: str | None = None


class AuditWriter(Protocol):
    def write(self, session: AsyncSession, entry: AuditEntry) -> None:
        """Add the row to `session`'s transaction, as the current tenant's actor and request."""
        ...


type ConsentPurpose = Literal[
    "booking_and_reminders",
    "abdm_linking",
    "teleconsult",
    "call_recording",
    "video_recording",
    "family_document_access",
    "pharmacy_share",
    "journey",
    "survey",
    "referrer_update",
    "waitlist_offers",
    "marketing",
]
type NoticeKind = Literal[
    "privacy_notice", "consent_text", "recording_notice", "teleconsult_consent", "guardian_consent"
]
type ConsentChannel = Literal["whatsapp", "telegram", "web", "voice", "desk", "sms"]
type ConsentActor = Literal["patient", "account_holder", "guardian", "staff_verbal"]
type ConsentState = Literal["given", "withdrawn"]


@dataclass(frozen=True, slots=True)
class Notice:
    """A published notice or consent text: what the person read before agreeing."""

    notice_version_id: UUID
    kind: NoticeKind
    locale: str
    version_no: int
    body_text: str


@dataclass(frozen=True, slots=True)
class ConsentGiven:
    """One consent to append to the ledger. `actor_id` is the staff member who heard a verbal consent."""

    purpose: ConsentPurpose
    notice: Notice
    channel: ConsentChannel
    actor_kind: ConsentActor
    patient_id: UUID | None = None
    account_holder_id: UUID | None = None
    actor_id: UUID | None = None
    on_behalf_of_minor: bool = False
    evidence_ref: str | None = None


class ConsentChecker(Protocol):
    async def published_notice(self, session: AsyncSession, kind: NoticeKind, locale: str) -> Notice | None:
        """The text people agree to now, in `locale`, or None when the hospital has not published one."""
        ...

    async def published_by_id(self, session: AsyncSession, notice_version_id: UUID) -> Notice | None:
        """That text, if it is the one published now for its kind and language."""
        ...

    async def record(self, session: AsyncSession, consent: ConsentGiven) -> UUID:
        """Append the consent in the caller's transaction; the ledger row's id."""
        ...

    async def has_consent(self, session: AsyncSession, patient_id: UUID, purpose: ConsentPurpose) -> bool:
        """Whether the newest ledger row of the person and purpose is a consent given."""
        ...

    async def consent_state(
        self, session: AsyncSession, patient_id: UUID, purpose: ConsentPurpose
    ) -> ConsentState | None:
        """The newest ledger row's action for the person and purpose, or None when the ledger has none."""
        ...

    async def holder_consent_state(
        self, session: AsyncSession, account_holder_id: UUID, purpose: ConsentPurpose
    ) -> ConsentState | None:
        """The same for an account holder's own rows: the consent a number's holder gave in a chat before any
        person was known (D-93)."""
        ...
